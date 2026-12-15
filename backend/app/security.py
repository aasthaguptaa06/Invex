"""Passwords, tokens, roles and permission checks for humans and AI agents."""
import hashlib
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .config import AGENT_TOKEN_MINUTES, JWT_SECRET, USER_TOKEN_HOURS
from .db import get_db
from .models import ActivityLog, Agent, User, now

# The single source of truth for who can do what. The UI only mirrors it.
PERMISSIONS = {
    "admin": {
        "products.read", "products.write", "products.delete", "stock.write",
        "sales.read", "sales.write", "data.import", "data.export",
        "users.manage", "agents.manage", "activity.read", "setup.run",
    },
    "manager": {
        "products.read", "products.write", "stock.write",
        "sales.read", "sales.write", "data.import", "data.export",
    },
    "analyst": {"products.read", "sales.read", "data.export"},
    "agent_viewer": {"products.read"},
    "agent_operator": {"products.read", "products.write", "stock.write", "sales.read", "sales.write"},
}
USER_ROLES = ("admin", "manager", "analyst")
AGENT_ROLES = ("agent_viewer", "agent_operator")


@dataclass
class Principal:
    id: int
    name: str
    type: str  # "user" or "agent"
    role: str
    source: str = "ui"  # ui, prompt, agent or mcp

    def can(self, permission: str) -> bool:
        return permission in PERMISSIONS.get(self.role, set())


# ---------- passwords and keys ----------
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode()[:72], hashed.encode())


def new_agent_key() -> str:
    return "invex_" + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


# ---------- tokens ----------
def make_token(kind: str, subject: int) -> tuple[str, int]:
    life = timedelta(hours=USER_TOKEN_HOURS) if kind == "user" else timedelta(minutes=AGENT_TOKEN_MINUTES)
    payload = {"typ": kind, "sub": str(subject), "exp": datetime.now(timezone.utc) + life}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256"), int(life.total_seconds())


def _read_token(request: Request, kind: str) -> int:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "Sign in first. Send the token as 'Authorization: Bearer <token>'.")
    try:
        data = jwt.decode(header[7:].strip(), JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "This token has expired. Sign in again.")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "This token is not valid.")
    if data.get("typ") != kind:
        raise HTTPException(401, f"This endpoint only accepts {kind} tokens.")
    return int(data["sub"])


# ---------- who is calling ----------
def current_user(request: Request, db: Session = Depends(get_db)) -> Principal:
    # The account is read on every request, so disabling it or changing its role works at once.
    user = db.get(User, _read_token(request, "user"))
    if not user or not user.active:
        raise HTTPException(401, "This account is disabled.")
    return Principal(user.id, user.email, "user", user.role)


def current_agent(request: Request, db: Session = Depends(get_db)) -> Principal:
    agent = db.get(Agent, _read_token(request, "agent"))
    if not agent or not agent.active:
        raise HTTPException(401, "This agent's access was revoked.")
    source = "mcp" if request.headers.get("x-invex-source") == "mcp" else "agent"
    return Principal(agent.id, agent.name, "agent", agent.role, source)


# ---------- permission checks ----------
def log(db: Session, who: Principal, action: str, detail: str = "", allowed: bool = True) -> None:
    """Adds an activity row. The caller commits it together with the change it describes."""
    db.add(ActivityLog(actor=who.name, actor_type=who.type, role=who.role, source=who.source,
                       action=action, detail=detail[:1000], allowed=allowed, created_at=now()))


def check(db: Session, who: Principal, permission: str) -> None:
    if not who.can(permission):
        db.rollback()
        log(db, who, permission, "Blocked: role does not have this permission", allowed=False)
        db.commit()
        raise HTTPException(403, f"The role '{who.role}' does not have the '{permission}' permission.")


def user_with(permission: str):
    def dependency(who: Principal = Depends(current_user), db: Session = Depends(get_db)) -> Principal:
        check(db, who, permission)
        return who
    return dependency


def agent_with(permission: str):
    def dependency(who: Principal = Depends(current_agent), db: Session = Depends(get_db)) -> Principal:
        check(db, who, permission)
        return who
    return dependency


# ---------- login throttle (in memory, per server process) ----------
_failures: dict[str, deque] = defaultdict(deque)


def throttle(key: str, limit: int = 10, window: int = 300) -> None:
    attempts = _failures[key]
    while attempts and attempts[0] < time.time() - window:
        attempts.popleft()
    if len(attempts) >= limit:
        raise HTTPException(429, "Too many failed attempts. Wait five minutes and try again.")


def record_failure(key: str) -> None:
    _failures[key].append(time.time())
