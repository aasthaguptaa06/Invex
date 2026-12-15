"""Human login, users, agents and the activity log."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ActivityLog, Agent, User
from ..schemas import Strict, iso
from ..security import (AGENT_ROLES, PERMISSIONS, USER_ROLES, Principal, current_user, hash_key, hash_password, log, make_token,
                        new_agent_key, record_failure, throttle, user_with, verify_password)

router = APIRouter(prefix="/api", tags=["Admin: access"])
_DUMMY_HASH = hash_password("not-a-real-password")


class Login(Strict):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class NewUser(Strict):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    password: str = Field(min_length=8, max_length=72)
    role: str


class UserEdit(Strict):
    role: str | None = None
    active: bool | None = None


class NewAgent(Strict):
    name: str = Field(min_length=1, max_length=120)
    role: str


class AgentEdit(Strict):
    active: bool


def user_json(u: User) -> dict:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "active": u.active, "created_at": iso(u.created_at)}


def agent_json(a: Agent) -> dict:
    return {"id": a.id, "name": a.name, "role": a.role, "active": a.active, "key_hint": a.key_hint,
            "permissions": sorted(PERMISSIONS[a.role]), "last_used_at": iso(a.last_used_at), "created_at": iso(a.created_at)}


@router.post("/auth/login")
def login(body: Login, request: Request, db: Session = Depends(get_db)):
    email = body.email.lower()
    key = f"user:{request.client.host if request.client else ''}:{email}"
    throttle(key)
    user = db.scalar(select(User).where(User.email == email))
    # The hash is checked even for unknown emails, so response time does not reveal which emails exist.
    matches = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not matches or not user.active:
        record_failure(key)
        raise HTTPException(401, "Wrong email or password.")
    token, seconds = make_token("user", user.id)
    log(db, Principal(user.id, user.email, "user", user.role), "login")
    db.commit()
    return {"token": token, "expires_in": seconds, "user": user_json(user), "permissions": sorted(PERMISSIONS[user.role])}


@router.get("/auth/me")
def me(who: Principal = Depends(current_user), db: Session = Depends(get_db)):
    return {"user": user_json(db.get(User, who.id)), "permissions": sorted(PERMISSIONS[who.role])}


@router.get("/roles")
def roles(_: Principal = Depends(current_user)):
    return {role: sorted(perms) for role, perms in PERMISSIONS.items()}


# ---------- users ----------
@router.get("/users")
def list_users(_: Principal = Depends(user_with("users.manage")), db: Session = Depends(get_db)):
    return [user_json(u) for u in db.scalars(select(User).order_by(User.id))]


@router.post("/users", status_code=201)
def add_user(body: NewUser, who: Principal = Depends(user_with("users.manage")), db: Session = Depends(get_db)):
    if body.role not in USER_ROLES:
        raise HTTPException(422, f"Role must be one of {', '.join(USER_ROLES)}.")
    if db.scalar(select(User.id).where(User.email == body.email.lower())):
        raise HTTPException(409, "Someone already uses that email.")
    user = User(name=body.name, email=body.email.lower(), role=body.role, password_hash=hash_password(body.password))
    db.add(user)
    log(db, who, "user.create", f"{user.email} as {user.role}")
    db.commit()
    return user_json(user)


@router.patch("/users/{user_id}")
def edit_user(user_id: int, body: UserEdit, who: Principal = Depends(user_with("users.manage")), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "That user does not exist.")
    if user.id == who.id:
        raise HTTPException(422, "You cannot change your own role or access.")
    if body.role is not None:
        if body.role not in USER_ROLES:
            raise HTTPException(422, f"Role must be one of {', '.join(USER_ROLES)}.")
        user.role = body.role
    if body.active is not None:
        user.active = body.active
    log(db, who, "user.update", f"{user.email}: role={user.role}, active={user.active}")
    db.commit()
    return user_json(user)


# ---------- agents ----------
def create_agent(db: Session, who: Principal, name: str, role: str) -> tuple[Agent, str]:
    """Returns the agent and its key. The key is never stored, so this is the only time it can be shown."""
    if role not in AGENT_ROLES:
        raise HTTPException(422, f"Role must be one of {', '.join(AGENT_ROLES)}.")
    key = new_agent_key()
    agent = Agent(name=name, role=role, key_hash=hash_key(key), key_hint=f"{key[:10]}…{key[-4:]}")
    db.add(agent)
    log(db, who, "agent.create", f"{name} as {role}")
    db.commit()
    return agent, key


@router.get("/agents")
def list_agents(_: Principal = Depends(user_with("agents.manage")), db: Session = Depends(get_db)):
    return [agent_json(a) for a in db.scalars(select(Agent).order_by(Agent.id))]


@router.post("/agents", status_code=201)
def add_agent(body: NewAgent, who: Principal = Depends(user_with("agents.manage")), db: Session = Depends(get_db)):
    agent, key = create_agent(db, who, body.name, body.role)
    return {**agent_json(agent), "api_key": key}


@router.patch("/agents/{agent_id}")
def edit_agent(agent_id: int, body: AgentEdit, who: Principal = Depends(user_with("agents.manage")), db: Session = Depends(get_db)):
    agent = db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "That agent does not exist.")
    agent.active = body.active
    log(db, who, "agent.update", f"{agent.name}: active={agent.active}")
    db.commit()
    return agent_json(agent)


# ---------- activity ----------
@router.get("/activity")
def activity(page: int = 1, limit: int = 50, source: str = "", blocked: bool = False,
             _: Principal = Depends(user_with("activity.read")), db: Session = Depends(get_db)):
    limit, page = max(1, min(limit, 200)), max(1, page)
    where = [ActivityLog.source == source] if source else []
    if blocked:
        where.append(ActivityLog.allowed.is_(False))
    total = db.scalar(select(func.count(ActivityLog.id)).where(*where))
    rows = db.scalars(select(ActivityLog).where(*where).order_by(ActivityLog.id.desc()).offset((page - 1) * limit).limit(limit))
    return {"total": total, "rows": [{"id": r.id, "actor": r.actor, "actor_type": r.actor_type, "role": r.role, "source": r.source,
                                      "action": r.action, "detail": r.detail, "allowed": r.allowed, "created_at": iso(r.created_at)}
                                     for r in rows]}
