"""Turns a dashboard spec into live numbers. Prompts only ever produce the spec, never the data."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Product, Sale, now
from .schemas import DashboardSpec, Filters, Widget, product_json
from .services import find_products, product_conditions, sale_conditions

SALES = {
    "revenue": func.sum(Sale.quantity * Sale.unit_price),
    "units": func.sum(Sale.quantity),
    "orders": func.count(Sale.id),
    "avg_order_value": func.sum(Sale.quantity * Sale.unit_price) / func.nullif(func.count(Sale.id), 0),
}
STOCK = {
    "stock_units": func.sum(Product.stock),
    "stock_value": func.sum(Product.stock * Product.price),
    "low_stock": func.count(Product.id),
    "product_count": func.count(Product.id),
}
MONEY = {"revenue", "avg_order_value", "stock_value"}


def _num(value) -> float:
    return round(float(value or 0), 2)


def _over_time(db: Session, w: Widget, where: list, days: int) -> list[dict]:
    per_day = func.date(Sale.sold_at)
    found = {str(d): (r, u, o) for d, r, u, o in db.execute(
        select(per_day, SALES["revenue"], SALES["units"], SALES["orders"]).where(*where).group_by(per_day))}
    buckets: dict[str, list] = {}
    today = now().date()
    for back in range(days - 1, -1, -1):
        day: date = today - timedelta(days=back)
        key = {"month": day.strftime("%Y-%m"),
               "week": (day - timedelta(days=day.weekday())).isoformat()}.get(w.group_by, day.isoformat())
        total = buckets.setdefault(key, [0, 0, 0])
        for i, value in enumerate(found.get(day.isoformat(), (0, 0, 0))):
            total[i] += float(value or 0)
    pick = {"revenue": lambda t: t[0], "units": lambda t: t[1], "orders": lambda t: t[2],
            "avg_order_value": lambda t: t[0] / t[2] if t[2] else 0}[w.metric]
    return [{"label": k, "value": _num(pick(t))} for k, t in buckets.items()]


def run_widget(db: Session, w: Widget, spec: DashboardSpec) -> dict:
    out = {**w.model_dump(), "unit": "INR" if w.metric in MONEY else "number"}
    f: Filters = spec.filters

    if w.metric in STOCK:
        where = product_conditions(f)
        if not f.status:
            where.append(Product.status == "active")
        if w.metric == "low_stock":
            where.append(Product.stock <= Product.reorder_level)
            if w.type != "kpi" and w.group_by in ("none", "product"):
                low = f.model_copy(update={"low_stock": True, "status": f.status or "active"})
                rows, total = find_products(db, low, "stock_asc", w.limit)
                return {**out, "type": "table", "kind": "products", "rows": [product_json(p) for p in rows], "total": total}
        groups = {"category": Product.category, "color": Product.color, "product": Product.title}
        if w.type == "kpi" or w.group_by not in groups:
            return {**out, "type": "kpi", "value": _num(db.scalar(select(STOCK[w.metric]).where(*where)))}
        group, value = groups[w.group_by], STOCK[w.metric]
    else:
        where = sale_conditions(f, spec.days)
        if w.type != "kpi" and w.group_by in ("day", "week", "month"):
            return {**out, "points": _over_time(db, w, where, spec.days)}
        groups = {"category": Sale.category, "product": Sale.title, "channel": Sale.channel, "color": Product.color}
        if w.type == "kpi" or w.group_by not in groups:
            return {**out, "type": "kpi", "value": _num(db.scalar(select(SALES[w.metric]).where(*where)))}
        group, value = groups[w.group_by], SALES[w.metric]

    query = select(group, value.label("v"))
    if w.metric in SALES and w.group_by == "color":
        query = query.join(Product, Product.id == Sale.product_id)
    rows = db.execute(query.where(*where).group_by(group).order_by(value.desc(), group).limit(w.limit)).all()
    return {**out, "type": "bar" if w.type == "line" else w.type,
            "points": [{"label": label or "Not set", "value": _num(v)} for label, v in rows]}


def run_dashboard(db: Session, spec: DashboardSpec) -> dict:
    return {"title": spec.title, "days": spec.days, "filters": spec.filters.given(),
            "widgets": [run_widget(db, w, spec) for w in spec.widgets]}


def W(title, type, metric, group_by="none", limit=10) -> Widget:
    return Widget(title=title, type=type, metric=metric, group_by=group_by, limit=limit)


def time_group(days: int) -> str:
    return "day" if days <= 45 else "week" if days <= 200 else "month"


def sales_widgets(days: int, top: int = 8) -> list[Widget]:
    return [W("Revenue", "kpi", "revenue"), W("Units sold", "kpi", "units"), W("Orders", "kpi", "orders"),
            W("Average order", "kpi", "avg_order_value"),
            W(f"Revenue by {time_group(days)}", "line", "revenue", time_group(days)),
            W("Revenue by category", "bar", "revenue", "category"),
            W("Top products by revenue", "bar", "revenue", "product", top)]


def stock_widgets() -> list[Widget]:
    return [W("Units in stock", "kpi", "stock_units"), W("Stock value", "kpi", "stock_value"),
            W("Low stock products", "kpi", "low_stock"), W("Active products", "kpi", "product_count"),
            W("Units in stock by category", "bar", "stock_units", "category"),
            W("Products to reorder", "table", "low_stock", "product", 10)]
