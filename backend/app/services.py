"""Every read and write of products and sales goes through here, whoever asks for it."""
import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Product, Sale, now
from .schemas import Filters, ProductChanges, ProductIn, SaleIn
from .security import Principal, check, log

STOCK_FIELDS = {"stock", "stock_delta", "reorder_level"}


# ---------- filters ----------
def _contains(column, text: str):
    escaped = text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return func.lower(column).like(f"%{escaped}%", escape="\\")


def product_conditions(f: Filters) -> list:
    where = []
    if f.sku:
        where.append(func.lower(Product.sku) == f.sku.lower())
    for word in (f.search or "").split():
        where.append(or_(*[_contains(c, word) for c in (Product.title, Product.sku, Product.color, Product.category)]))
    if f.categories:
        where.append(func.lower(Product.category).in_([c.lower() for c in f.categories]))
    if f.color:
        where.append(_contains(Product.color, f.color))
    if f.status:
        where.append(Product.status == f.status)
    if f.low_stock:
        where.append(Product.stock <= Product.reorder_level)
    if f.out_of_stock:
        where.append(Product.stock == 0)
    if f.min_price is not None:
        where.append(Product.price >= f.min_price)
    if f.max_price is not None:
        where.append(Product.price <= f.max_price)
    if f.min_stock is not None:
        where.append(Product.stock >= f.min_stock)
    if f.max_stock is not None:
        where.append(Product.stock <= f.max_stock)
    return where


SORTS = {
    "title": (Product.title, Product.id),
    "price_asc": (Product.price, Product.id),
    "price_desc": (Product.price.desc(), Product.id),
    "stock_asc": (Product.stock, Product.id),
    "stock_desc": (Product.stock.desc(), Product.id),
    "newest": (Product.created_at.desc(), Product.id.desc()),
}


# ---------- reads ----------
def find_products(db: Session, f: Filters, sort: str = "title", limit: int | None = None, offset: int = 0):
    where = product_conditions(f)
    total = db.scalar(select(func.count(Product.id)).where(*where))
    query = select(Product).where(*where).order_by(*SORTS[sort]).offset(offset)
    return db.scalars(query.limit(limit) if limit else query).all(), total


def get_product(db: Session, sku: str) -> Product:
    product = db.scalar(select(Product).where(func.lower(Product.sku) == sku.strip().lower()))
    if not product:
        raise HTTPException(404, f"No product has the SKU '{sku}'.")
    return product


def sale_conditions(f: Filters | None = None, days: int | None = None) -> list:
    where = []
    if days:
        start = (now() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0)
        where.append(Sale.sold_at >= start)
    if f:
        if f.sku:
            where.append(func.lower(Sale.sku) == f.sku.lower())
        if f.categories:
            where.append(func.lower(Sale.category).in_([c.lower() for c in f.categories]))
        for word in (f.search or "").split():
            where.append(or_(*[_contains(c, word) for c in (Sale.title, Sale.sku, Sale.category, Sale.channel, Sale.order_id)]))
        if f.color:
            where.append(_contains(Sale.title, f.color))
        rest = Filters(**{k: v for k, v in f.given().items() if k not in ("sku", "categories", "search", "color")})
        if rest.given():
            where.append(Sale.product_id.in_(select(Product.id).where(*product_conditions(rest))))
    return where


def find_sales(db: Session, f: Filters | None = None, days: int | None = None,
               limit: int | None = None, offset: int = 0):
    where = sale_conditions(f, days)
    total, revenue, units = db.execute(
        select(func.count(Sale.id), func.sum(Sale.quantity * Sale.unit_price), func.sum(Sale.quantity)).where(*where)
    ).one()
    query = select(Sale).where(*where).order_by(Sale.sold_at.desc(), Sale.id.desc()).offset(offset)
    rows = db.scalars(query.limit(limit) if limit else query).all()
    return rows, {"total": total, "revenue": round(revenue or 0, 2), "units": units or 0}


def categories(db: Session) -> list[str]:
    return list(db.scalars(select(Product.category).distinct().order_by(Product.category)))


# ---------- writes ----------
def create_product(db: Session, who: Principal, data: ProductIn) -> Product:
    check(db, who, "products.write")
    values = data.model_dump()
    values["sku"] = values["sku"] or f"INX-{uuid.uuid4().hex[:8].upper()}"
    if db.scalar(select(Product.id).where(func.lower(Product.sku) == values["sku"].lower())):
        raise HTTPException(409, f"The SKU '{values['sku']}' is already in use.")
    product = Product(**values)
    db.add(product)
    log(db, who, "product.create", f"{product.sku} {product.title}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"The SKU '{values['sku']}' is already in use.")
    return product


def check_changes(db: Session, who: Principal, changes: ProductChanges) -> dict:
    given = changes.given()
    if not given:
        raise HTTPException(422, "Say what to change, for example the price or the stock.")
    if STOCK_FIELDS & given.keys():
        check(db, who, "stock.write")
    if given.keys() - STOCK_FIELDS:
        check(db, who, "products.write")
    return given


def update_products(db: Session, who: Principal, products: list[Product], changes: ProductChanges) -> list[Product]:
    """Applies the change to all the products, or to none of them if one would end up invalid."""
    given = check_changes(db, who, changes)
    plain = {k: v for k, v in given.items() if k not in ("price_percent", "price_delta", "stock_delta")}
    ids = [p.id for p in products]
    for product in products:
        values = dict(plain)
        price = values.get("price", product.price)
        price = price * (1 + given.get("price_percent", 0) / 100) + given.get("price_delta", 0)
        if price < 0:
            db.rollback()
            raise HTTPException(422, f"That would make the price of {product.sku} negative. Nothing was changed.")
        if {"price", "price_percent", "price_delta"} & given.keys():
            values["price"] = round(price, 2)
        condition = [Product.id == product.id]
        if "stock_delta" in given:
            # Done inside the database so two people adjusting stock at once cannot overwrite each other.
            base = values["stock"] if "stock" in values else Product.stock
            values["stock"] = base + given["stock_delta"]
            condition.append(base + given["stock_delta"] >= 0)
        done = db.execute(update(Product).where(and_(*condition)).values(**values, updated_at=now())
                          .execution_options(synchronize_session=False))
        if done.rowcount == 0:
            db.rollback()
            raise HTTPException(422, f"{product.sku} does not have enough stock for that. Nothing was changed.")
    what = ", ".join(f"{k}={v}" for k, v in given.items())
    names = ", ".join(p.sku for p in products[:10]) + (f" and {len(products) - 10} more" if len(products) > 10 else "")
    log(db, who, "product.update", f"{what} on {names}")
    db.commit()
    db.expire_all()
    return list(db.scalars(select(Product).where(Product.id.in_(ids)).order_by(Product.title)))


def delete_products(db: Session, who: Principal, products: list[Product]) -> int:
    check(db, who, "products.delete")
    names = ", ".join(p.sku for p in products[:10]) + (f" and {len(products) - 10} more" if len(products) > 10 else "")
    ids = [p.id for p in products]
    db.execute(update(Sale).where(Sale.product_id.in_(ids)).values(product_id=None))
    for product in products:
        db.delete(product)
    log(db, who, "product.delete", names)
    db.commit()
    return len(ids)


def record_sale(db: Session, who: Principal, data: SaleIn) -> Sale:
    """Saves the sale and takes the units out of stock in one step."""
    check(db, who, "sales.write")
    product = get_product(db, data.sku)
    order_id = data.order_id or f"INV-{uuid.uuid4().hex[:10].upper()}"
    if db.scalar(select(Sale.id).where(Sale.order_id == order_id)):
        raise HTTPException(409, f"The order '{order_id}' is already recorded.")
    done = db.execute(
        update(Product).where(Product.id == product.id, Product.stock >= data.quantity)
        .values(stock=Product.stock - data.quantity, updated_at=now())
        .execution_options(synchronize_session=False))
    if done.rowcount == 0:
        db.rollback()
        raise HTTPException(422, f"Only {get_product(db, data.sku).stock} units of {product.sku} are in stock.")
    sale = Sale(product_id=product.id, order_id=order_id, sku=product.sku, title=product.title,
                category=product.category, quantity=data.quantity, channel=data.channel, sold_at=now(),
                unit_price=product.price if data.unit_price is None else data.unit_price)
    db.add(sale)
    log(db, who, "sale.create", f"{data.quantity} x {product.sku} via {data.channel}")
    db.commit()
    db.expire_all()
    return sale
