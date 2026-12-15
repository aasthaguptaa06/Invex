"""Products, sales, files, dashboards, prompts and brand setup for the admin panel. Human tokens only."""
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import shopify
from ..brand import (BrandError, add_sample_numbers, agentic_site_zip, brand_name, load_catalog, pull_catalog, set_setting,
                     shopify_csv)
from ..config import LLM_API_KEY, LLM_MODEL, MAX_UPLOAD_BYTES
from ..dashboards import run_dashboard, sales_widgets, stock_widgets
from ..db import get_db
from ..excel import COLUMNS, build_file, export_rows, import_file
from ..models import Dashboard
from ..prompts import EXAMPLES, NotUnderstood, run_plan, understand
from ..schemas import DashboardSpec, Filters, Plan, ProductChanges, ProductIn, SaleIn, Sort, Strict, iso, product_json, sale_json
from ..security import Principal, check, current_user, log, user_with
from ..services import (categories, create_product, delete_products, find_products, find_sales, get_product, record_sale,
                        update_products)
from .auth import create_agent

router = APIRouter(prefix="/api", tags=["Admin: store"])
Dataset = Literal["inventory", "sales"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def filter_params(
    sku: str | None = None, search: str | None = None, categories: Annotated[list[str] | None, Query()] = None,
    category: str | None = None, color: str | None = None, status: Literal["active", "archived"] | None = None,
    low_stock: bool | None = None, out_of_stock: bool | None = None, min_price: float | None = None, max_price: float | None = None,
    min_stock: int | None = None, max_stock: int | None = None,
) -> Filters:
    return Filters(sku=sku, search=search, categories=categories or ([category] if category else None), color=color, status=status,
                   low_stock=low_stock, out_of_stock=out_of_stock, min_price=min_price, max_price=max_price,
                   min_stock=min_stock, max_stock=max_stock)


def file_response(content: bytes, name: str) -> Response:
    kind = {"csv": "text/csv; charset=utf-8", "zip": "application/zip"}.get(name.rsplit(".", 1)[-1], XLSX)
    return Response(content, media_type=kind, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def read_upload(upload: UploadFile) -> bytes:
    content = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 5 MB.")
    return content


# ---------- store info and overview ----------
@router.get("/store")
def store(_: Principal = Depends(current_user), db: Session = Depends(get_db)):
    return {"brand": brand_name(db), "categories": categories(db), "prompt_engine": LLM_MODEL if LLM_API_KEY else "built-in",
            "shopify": shopify.configured(), "examples": EXAMPLES}


@router.get("/overview")
def overview(days: int = Query(30, ge=1, le=730), _: Principal = Depends(user_with("sales.read")), db: Session = Depends(get_db)):
    sales, stock = sales_widgets(days), stock_widgets()
    return run_dashboard(db, DashboardSpec(title="Overview", days=days, widgets=sales[:3] + [stock[2]] + sales[4:] + stock[4:]))


# ---------- products ----------
@router.get("/products")
def products(f: Filters = Depends(filter_params), sort: Sort = "title", page: int = Query(1, ge=1), limit: int = Query(25, ge=1, le=200),
             _: Principal = Depends(user_with("products.read")), db: Session = Depends(get_db)):
    rows, total = find_products(db, f, sort, limit, (page - 1) * limit)
    return {"total": total, "page": page, "rows": [product_json(p) for p in rows]}


@router.post("/products", status_code=201)
def add_product(body: ProductIn, who: Principal = Depends(current_user), db: Session = Depends(get_db)):
    return product_json(create_product(db, who, body))


@router.patch("/products/{sku:path}")
def edit_product(sku: str, body: ProductChanges, who: Principal = Depends(current_user), db: Session = Depends(get_db)):
    return product_json(update_products(db, who, [get_product(db, sku)], body)[0])


@router.delete("/products/{sku:path}")
def remove_product(sku: str, who: Principal = Depends(user_with("products.delete")), db: Session = Depends(get_db)):
    delete_products(db, who, [get_product(db, sku)])
    return {"deleted": sku}


# ---------- sales ----------
@router.get("/sales")
def sales(f: Filters = Depends(filter_params), days: int | None = Query(None, ge=1, le=730), page: int = Query(1, ge=1),
          limit: int = Query(25, ge=1, le=200), _: Principal = Depends(user_with("sales.read")), db: Session = Depends(get_db)):
    rows, sums = find_sales(db, f, days, limit, (page - 1) * limit)
    return {**sums, "page": page, "rows": [sale_json(s) for s in rows]}


@router.post("/sales", status_code=201)
def add_sale(body: SaleIn, who: Principal = Depends(current_user), db: Session = Depends(get_db)):
    return sale_json(record_sale(db, who, body))


# ---------- Excel and CSV ----------
@router.get("/export/{dataset}")
def export(dataset: Dataset, format: Literal["xlsx", "csv"] = "xlsx", days: int | None = Query(None, ge=1, le=730),
           f: Filters = Depends(filter_params), who: Principal = Depends(user_with("data.export")), db: Session = Depends(get_db)):
    if dataset == "sales":
        check(db, who, "sales.read")
    rows = export_rows(db, dataset, f, days)
    log(db, who, f"{dataset}.export", f"{len(rows)} rows as {format}")
    db.commit()
    return file_response(build_file(COLUMNS[dataset], rows, format, dataset.title()), f"invex-{dataset}.{format}")


@router.get("/template/{dataset}")
def template(dataset: Dataset, _: Principal = Depends(current_user)):
    example = {"inventory": ["SKU-001", "Linen Summer Shirt", "Casual Shirts", "White", "S,M,L,XL", 2499, 40, 10, "active", "", ""],
               "sales": ["ORDER-001", "8909520548714", "", "", 2, 1499, "Website", "2026-12-01"]}[dataset]
    return file_response(build_file(COLUMNS[dataset], [example], "xlsx", dataset.title()), f"invex-{dataset}-template.xlsx")


@router.post("/import/{dataset}")
def upload(dataset: Dataset, file: UploadFile = File(), who: Principal = Depends(user_with("data.import")), db: Session = Depends(get_db)):
    return import_file(db, who, dataset, file.filename or "", read_upload(file))


# ---------- prompts ----------
class Confirm(Strict):
    plan: Plan
    total: int = Field(ge=0)


def as_prompt(who: Principal) -> Principal:
    who.source = "prompt"
    return who


@router.post("/prompt")
def prompt(prompt: str = Form(min_length=1, max_length=1000), file: UploadFile | None = File(None),
           who: Principal = Depends(current_user), db: Session = Depends(get_db)):
    as_prompt(who)
    try:
        plan, engine = understand(prompt, db)
    except NotUnderstood as problem:
        return {"type": "help", "message": str(problem), "examples": EXAMPLES}
    if plan.action == "import" and file is not None:
        result = import_file(db, who, plan.dataset, file.filename or "", read_upload(file))
        return {"type": "import", "engine": engine, "action": "import", "result": result,
                "message": f"Uploaded {file.filename}: {result['created']} added, {result['updated']} updated."}
    return {**run_plan(db, who, plan), "engine": engine, "action": plan.action,
            "plan": plan.model_dump(exclude_defaults=True) | {"action": plan.action}}


@router.post("/prompt/confirm")
def confirm(body: Confirm, who: Principal = Depends(current_user), db: Session = Depends(get_db)):
    return {**run_plan(db, as_prompt(who), body.plan, confirmed=body.total), "action": body.plan.action,
            "plan": body.plan.model_dump(exclude_defaults=True) | {"action": body.plan.action}}


# ---------- saved dashboards ----------
class SaveDashboard(Strict):
    name: str = Field(min_length=1, max_length=160)
    prompt: str = Field("", max_length=1000)
    spec: DashboardSpec


@router.get("/dashboards")
def dashboards(_: Principal = Depends(user_with("sales.read")), db: Session = Depends(get_db)):
    return [{"id": d.id, "name": d.name, "prompt": d.prompt, "created_by": d.created_by, "created_at": iso(d.created_at)}
            for d in db.scalars(select(Dashboard).order_by(Dashboard.id.desc()))]


@router.post("/dashboards", status_code=201)
def save_dashboard(body: SaveDashboard, who: Principal = Depends(user_with("sales.read")), db: Session = Depends(get_db)):
    row = Dashboard(name=body.name, prompt=body.prompt, spec=body.spec.model_dump_json(), created_by=who.name)
    db.add(row)
    log(db, who, "dashboard.save", body.name)
    db.commit()
    return {"id": row.id, "name": row.name}


@router.get("/dashboards/{dashboard_id}")
def open_dashboard(dashboard_id: int, _: Principal = Depends(user_with("sales.read")), db: Session = Depends(get_db)):
    row = db.get(Dashboard, dashboard_id)
    if not row:
        raise HTTPException(404, "That dashboard was deleted.")
    return {"id": row.id, "name": row.name, "prompt": row.prompt, "dashboard": run_dashboard(db, DashboardSpec(**json.loads(row.spec)))}


@router.delete("/dashboards/{dashboard_id}")
def delete_dashboard(dashboard_id: int, who: Principal = Depends(user_with("sales.read")), db: Session = Depends(get_db)):
    row = db.get(Dashboard, dashboard_id)
    if not row:
        raise HTTPException(404, "That dashboard was already deleted.")
    if row.created_by != who.name and who.role != "admin":
        raise HTTPException(403, "Only the person who saved it, or an admin, can delete it.")
    db.delete(row)
    log(db, who, "dashboard.delete", row.name)
    db.commit()
    return {"deleted": dashboard_id}


# ---------- brand setup ----------
@router.post("/setup/brand")
def setup_brand(request: Request, url: str = Form(max_length=300), name: str = Form("", max_length=80), limit: int = Form(100, ge=1, le=500),
                replace: bool = Form(False), sample_numbers: bool = Form(False), push_to_shopify: bool = Form(False),
                inventory: UploadFile | None = File(None), sales: UploadFile | None = File(None),
                who: Principal = Depends(user_with("setup.run")), db: Session = Depends(get_db)):
    """The setup workflow: brand URL + database files in, base store + agentic JSON site out."""
    try:
        items = pull_catalog(url, limit)
    except BrandError as problem:
        raise HTTPException(422, str(problem))
    return finish_setup(db, who, str(request.base_url).rstrip("/"), items, url, name, replace, sample_numbers, push_to_shopify,
                        (inventory.filename, read_upload(inventory)) if inventory else None,
                        (sales.filename, read_upload(sales)) if sales else None)


def finish_setup(db: Session, who: Principal, base_url: str, items, url: str, name: str, replace: bool, sample_numbers: bool,
                 push_to_shopify: bool, inventory: tuple | None, sales: tuple | None) -> dict:
    host = url.split("://")[-1].split("/")[0].removeprefix("www.")
    brand = name.strip() or host.split(".")[0].title()
    steps = [{"step": "Catalog pulled", "detail": f"{len(items)} products from {host}"}]
    loaded = load_catalog(db, items, replace)
    steps.append({"step": "Database loaded", "detail": f"{loaded['created']} added, {loaded['updated']} updated"})
    set_setting(db, "brand_name", brand)
    set_setting(db, "brand_url", url)
    if sample_numbers and replace:
        steps.append({"step": "Sample stock and sales added", "detail": f"{add_sample_numbers(db)} sample sales"})
    log(db, who, "setup.run", f"{brand}: {loaded['created']} products added, {loaded['updated']} updated")
    for dataset, upload_ in (("inventory", inventory), ("sales", sales)):
        if upload_:
            r = import_file(db, who, dataset, *upload_)
            steps.append({"step": f"Your {dataset} file loaded", "detail": f"{r['created']} added, {r['updated']} updated, "
                          f"{r['skipped']} skipped, {len(r['errors'])} with problems", "errors": r["errors"][:20]})
    db.commit()
    if push_to_shopify:
        try:
            pushed = shopify.push_catalog(db)
            steps.append({"step": "Shopify store filled", "detail": f"{pushed['pushed']} products at {pushed['store']}", "errors": pushed["problems"][:20]})
        except BrandError as problem:
            steps.append({"step": "Shopify push failed", "detail": str(problem), "failed": True})
    else:
        steps.append({"step": "Shopify import file ready", "detail": "Download it and use Shopify admin, Products, Import"})
    agent, key = create_agent(db, who, f"{brand} store agent", "agent_viewer")
    steps.append({"step": "Agentic site live", "detail": f"{base_url}/agent"})
    return {"brand": brand, "steps": steps, "agent": {"name": agent.name, "role": agent.role, "api_key": key},
            "urls": {"agentic_site": f"{base_url}/agent", "mcp": f"{base_url}/mcp"}}


@router.get("/setup/shopify.csv")
def download_shopify(_: Principal = Depends(user_with("setup.run")), db: Session = Depends(get_db)):
    return file_response(shopify_csv(db), "shopify-products.csv")


@router.get("/setup/agentic-site.zip")
def download_agentic(request: Request, _: Principal = Depends(user_with("setup.run")), db: Session = Depends(get_db)):
    return file_response(agentic_site_zip(db, str(request.base_url).rstrip("/")), "agentic-site.zip")
