"""The agentic version of the store: JSON only, for AI agents. Agent tokens only."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..brand import brand_name, discovery, llms_txt
from ..config import AGENT_TOKEN_MINUTES
from ..dashboards import W, run_dashboard
from ..db import get_db
from ..models import Agent, now
from ..schemas import DashboardSpec, Filters, ProductChanges, ProductIn, SaleIn, Sort, Strict, product_json, sale_json
from ..security import (PERMISSIONS, Principal, agent_with, current_agent, hash_key, log, make_token)
from ..services import (create_product, delete_products, find_products, find_sales, get_product, record_sale, update_products)
from .admin import filter_params

router = APIRouter(tags=["Agentic site (JSON)"])


def ok(data, **meta) -> dict:
    return {"ok": True, "data": data, "meta": {"generated_at": now().isoformat() + "Z", **meta}}


def base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


# ---------- public discovery ----------
@router.get("/agent")
@router.get("/.well-known/agent.json", include_in_schema=False)
def index(request: Request, db: Session = Depends(get_db)):
    """Start here. Describes every endpoint and how to sign in."""
    return discovery(base(request), brand_name(db))


@router.get("/llms.txt", response_class=PlainTextResponse)
def llms(request: Request, db: Session = Depends(get_db)):
    return llms_txt(base(request), brand_name(db))


# ---------- agent login ----------
class KeyLogin(Strict):
    api_key: str = Field(min_length=8, max_length=200)


@router.post("/agent/v1/auth/token")
def token(body: KeyLogin, request: Request, db: Session = Depends(get_db)):
    # No lockout here: keys are 256 random bits, and every MCP caller would share one lockout.
    agent = db.scalar(select(Agent).where(Agent.key_hash == hash_key(body.api_key)))
    if not agent or not agent.active:
        raise HTTPException(401, "This agent key is not valid or was revoked.")
    agent.last_used_at = now()
    access, seconds = make_token("agent", agent.id)
    source = "mcp" if request.headers.get("x-invex-source") == "mcp" else "agent"
    log(db, Principal(agent.id, agent.name, "agent", agent.role, source), "login")
    db.commit()
    return ok({"access_token": access, "token_type": "bearer", "expires_in": seconds,
               "agent": agent.name, "role": agent.role, "permissions": sorted(PERMISSIONS[agent.role])})


@router.get("/agent/v1/me")
def me(who: Principal = Depends(current_agent)):
    return ok({"agent": who.name, "role": who.role, "permissions": sorted(PERMISSIONS[who.role]), "token_minutes": AGENT_TOKEN_MINUTES})


# ---------- catalog and inventory ----------
@router.get("/agent/v1/catalog")
def catalog(f: Filters = Depends(filter_params), sort: Sort = "title", page: int = Query(1, ge=1), limit: int = Query(50, ge=1, le=200),
            _: Principal = Depends(agent_with("products.read")), db: Session = Depends(get_db)):
    rows, total = find_products(db, f, sort, limit, (page - 1) * limit)
    return ok([product_json(p) for p in rows], brand=brand_name(db), total=total, page=page, limit=limit, has_more=page * limit < total)


@router.get("/agent/v1/catalog/{sku:path}")
def catalog_item(sku: str, _: Principal = Depends(agent_with("products.read")), db: Session = Depends(get_db)):
    return ok(product_json(get_product(db, sku)))


def stock_json(p) -> dict:
    data = product_json(p)
    return {k: data[k] for k in ("sku", "title", "category", "stock", "reorder_level", "low_stock", "status", "updated_at")}


@router.get("/agent/v1/inventory")
def inventory(f: Filters = Depends(filter_params), page: int = Query(1, ge=1), limit: int = Query(50, ge=1, le=200),
              _: Principal = Depends(agent_with("products.read")), db: Session = Depends(get_db)):
    rows, total = find_products(db, f, "stock_asc", limit, (page - 1) * limit)
    return ok([stock_json(p) for p in rows], total=total, page=page, limit=limit, has_more=page * limit < total)


class StockChange(Strict):
    stock: int | None = Field(None, ge=0, le=10_000_000, description="Set stock to exactly this")
    adjust_by: int | None = Field(None, ge=-10_000_000, le=10_000_000, description="Add this many units, or remove if negative")
    reorder_level: int | None = Field(None, ge=0, le=10_000_000)


@router.patch("/agent/v1/inventory/{sku:path}")
def change_stock(sku: str, body: StockChange, who: Principal = Depends(agent_with("stock.write")), db: Session = Depends(get_db)):
    changes = ProductChanges(stock=body.stock, stock_delta=body.adjust_by, reorder_level=body.reorder_level)
    return ok(stock_json(update_products(db, who, [get_product(db, sku)], changes)[0]))


@router.post("/agent/v1/products", status_code=201)
def add_product(body: ProductIn, who: Principal = Depends(agent_with("products.write")), db: Session = Depends(get_db)):
    return ok(product_json(create_product(db, who, body)))


@router.patch("/agent/v1/products/{sku:path}")
def edit_product(sku: str, body: ProductChanges, who: Principal = Depends(current_agent), db: Session = Depends(get_db)):
    return ok(product_json(update_products(db, who, [get_product(db, sku)], body)[0]))


@router.delete("/agent/v1/products/{sku:path}")
def remove_product(sku: str, who: Principal = Depends(agent_with("products.delete")), db: Session = Depends(get_db)):
    delete_products(db, who, [get_product(db, sku)])
    return ok({"deleted": sku})


# ---------- sales and admin data ----------
@router.get("/agent/v1/sales")
def sales(f: Filters = Depends(filter_params), days: int = Query(30, ge=1, le=730), page: int = Query(1, ge=1),
          limit: int = Query(50, ge=1, le=200), _: Principal = Depends(agent_with("sales.read")), db: Session = Depends(get_db)):
    rows, sums = find_sales(db, f, days, limit, (page - 1) * limit)
    return ok([sale_json(s) for s in rows], days=days, page=page, limit=limit, has_more=page * limit < sums["total"], **sums)


@router.post("/agent/v1/sales", status_code=201)
def add_sale(body: SaleIn, who: Principal = Depends(agent_with("sales.write")), db: Session = Depends(get_db)):
    return ok(sale_json(record_sale(db, who, body)))


@router.get("/agent/v1/summary")
def summary(days: int = Query(30, ge=1, le=730), group_by: Literal["category", "product", "channel"] = "category",
            _: Principal = Depends(agent_with("sales.read")), db: Session = Depends(get_db)):
    metrics = ("revenue", "units", "orders", "stock_units", "stock_value", "low_stock", "product_count")
    spec = DashboardSpec(days=days, widgets=[W(m, "kpi", m) for m in metrics] + [W("breakdown", "bar", "revenue", group_by, 20)])
    widgets = run_dashboard(db, spec)["widgets"]
    return ok({**{w["metric"]: w["value"] for w in widgets[:-1]}, f"revenue_by_{group_by}": widgets[-1]["points"]}, days=days, currency="INR")
