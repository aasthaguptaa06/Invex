"""Brand setup: a brand URL plus (optionally) database files in, a working store and its agentic version out."""
import io
import ipaddress
import json
import random
import re
import socket
import zipfile
from datetime import timedelta
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .excel import build_file
from .models import Product, Sale, Setting, now
from .schemas import ProductIn, product_json
from .services import categories

CATEGORY_NAMES = {"men-tshirts": "T-Shirts & Polos", "men-trousers": "Trousers", "three piece suits": "Suits", "two piece suits": "Suits"}


class BrandError(Exception):
    pass


# ---------- pulling the catalog ----------
def _check_public(url: str) -> None:
    """Refuses addresses inside the server's own network."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise BrandError("Use the brand's full https:// address.")
    try:
        found = {info[4][0] for info in socket.getaddrinfo(parts.hostname, 443, proto=socket.IPPROTO_TCP)}
    except OSError:
        raise BrandError(f"{parts.hostname} could not be found. Check the address.")
    if not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise BrandError("That address is not a public website.")


def _get_json(url: str, guard: bool) -> dict:
    for _ in range(4):
        if guard:
            _check_public(url)
        try:
            reply = httpx.get(url, timeout=20, headers={"User-Agent": "Invex/1.0 (catalog import)"})
        except httpx.HTTPError as error:
            raise BrandError(f"The store did not answer ({type(error).__name__}).")
        if reply.is_redirect:
            url = urljoin(url, reply.headers["location"])
            continue
        if reply.status_code != 200 or len(reply.content) > 20_000_000:
            raise BrandError(f"The store answered with status {reply.status_code} for {url}.")
        try:
            return reply.json()
        except ValueError:
            raise BrandError("This site has no public product feed. The importer works with Shopify stores, "
                             "which serve one at /products.json. For other brands, upload an inventory file instead.")
    raise BrandError("The store redirects too many times.")


def tidy_category(raw: str) -> str:
    raw = (raw or "").strip()
    return CATEGORY_NAMES.get(raw.lower()) or (raw.replace("-", " ").title() if raw.islower() or raw.isupper() else raw) or "Uncategorised"


def normalise(item: dict, site: str) -> ProductIn | None:
    """One Shopify product becomes one Invex product."""
    variants = item.get("variants") or []
    if not variants or not item.get("title"):
        return None
    options = [str(o.get("name", "")).lower() for o in item.get("options") or []]

    def values(*names) -> list[str]:
        for i, name in enumerate(options[:3], start=1):
            if any(n in name for n in names):
                return list(dict.fromkeys(str(v[f"option{i}"]) for v in variants if v.get(f"option{i}")))
        return []

    images = item.get("images") or []
    return ProductIn(
        sku=str(variants[0].get("sku") or item.get("handle") or item["id"])[:80],
        title=item["title"][:250], category=tidy_category(item.get("product_type"))[:120],
        color=(values("color", "colour") or [""])[0][:80], sizes=",".join(values("size"))[:250],
        price=float(variants[0].get("price") or 0),
        image_url=(images[0].get("src") or "")[:1000] if images else "",
        source_url=f"{site}/products/{item.get('handle', '')}")


def pull_catalog(url: str, limit: int = 100, guard: bool = True) -> list[ProductIn]:
    url = url.strip() if "://" in url else "https://" + url.strip()
    parts = urlsplit(url)
    site = f"{parts.scheme}://{parts.netloc}"
    found: dict[str, ProductIn] = {}
    for page in range(1, 21):
        items = _get_json(f"{site}/products.json?limit=250&page={page}", guard).get("products", [])
        for item in items:
            try:
                product = normalise(item, site)
            except (ValueError, TypeError, KeyError):
                continue
            if product:
                found.setdefault(product.sku.lower(), product)
        if not items or len(found) >= limit:
            break
    if not found:
        raise BrandError("The store's product feed is empty.")
    return list(found.values())[:limit]


# ---------- loading ----------
def load_catalog(db: Session, items: list[ProductIn], replace: bool) -> dict:
    """Adds to the session without committing, so a failed setup leaves the old store intact."""
    if replace:
        db.execute(delete(Sale))
        db.execute(delete(Product))
        db.expire_all()
    known = {p.sku.lower(): p for p in db.scalars(select(Product))}
    created = updated = 0
    for item in items:
        product = known.get(item.sku.lower())
        if product:  # refresh catalog details, keep the stock the team has been managing
            for name in ("title", "category", "color", "sizes", "price", "image_url", "source_url"):
                setattr(product, name, getattr(item, name))
            updated += 1
        else:
            db.add(Product(**item.model_dump()))
            created += 1
    db.flush()
    return {"created": created, "updated": updated}


def add_sample_numbers(db: Session, days: int = 120) -> int:
    """Made-up stock and sales for demos. A brand's real figures are private, so these are clearly sample data."""
    rng = random.Random(7)
    products = list(db.scalars(select(Product).order_by(Product.sku)))
    start = now().replace(hour=0, minute=0, second=0) - timedelta(days=days - 1)
    pull = {}
    for product in products:
        product.reorder_level = rng.choice([10, 15, 20])
        product.stock = rng.choices([0, rng.randint(2, product.reorder_level), rng.randint(25, 160)], [3, 14, 83])[0]
        # cheaper things sell more often, and some styles are simply more popular
        pull[product.id] = rng.uniform(0.3, 2.2) * (3000 / max(product.price, 500)) ** 0.6
    weights = [pull[p.id] for p in products]
    count = 0
    for day in range(days):
        date = start + timedelta(days=day)
        busy = 1.5 if date.weekday() >= 5 else 1.0
        for _ in range(int(rng.gauss(5 + 4 * day / days, 2) * busy) if products else 0):
            product = rng.choices(products, weights)[0]
            when = min(date + timedelta(minutes=rng.randint(240, 1080)), now())
            count += 1
            db.add(Sale(order_id=f"SAMPLE-{count:05d}", product_id=product.id, sku=product.sku, title=product.title,
                        category=product.category, quantity=rng.choices([1, 2, 3], [80, 16, 4])[0], unit_price=product.price,
                        channel=rng.choices(["Website", "Amazon", "Myntra", "Retail Store"], [45, 20, 20, 15])[0], sold_at=when))
    db.flush()
    return count


def set_setting(db: Session, key: str, value: str) -> None:
    db.merge(Setting(key=key, value=value))


def brand_name(db: Session) -> str:
    row = db.get(Setting, "brand_name")
    return row.value if row else "Demo brand"


# ---------- outputs ----------
def discovery(base_url: str, brand: str) -> dict:
    v1 = f"{base_url}/agent/v1"
    return {
        "name": f"{brand} agentic store", "description": f"Machine-readable catalog, inventory and sales for {brand}. JSON only.",
        "version": "1.0",
        "authentication": {
            "type": "api_key_to_bearer_token", "token_url": f"{v1}/auth/token", "request": {"api_key": "<agent key>"},
            "then": "Send 'Authorization: Bearer <access_token>' on every call. Tokens last 60 minutes."},
        "mcp": {"url": f"{base_url}/mcp", "transport": "streamable-http", "header": "Authorization: Bearer <agent key>"},
        "endpoints": [
            {"method": "GET", "url": f"{v1}/me", "permission": None, "purpose": "Who am I and what may I do"},
            {"method": "GET", "url": f"{v1}/catalog", "permission": "products.read", "purpose": "Products. Filters: search, category, color, min_price, max_price, page, limit"},
            {"method": "GET", "url": f"{v1}/catalog/{{sku}}", "permission": "products.read", "purpose": "One product"},
            {"method": "GET", "url": f"{v1}/inventory", "permission": "products.read", "purpose": "Stock levels. Filters: low_stock, out_of_stock, category"},
            {"method": "PATCH", "url": f"{v1}/inventory/{{sku}}", "permission": "stock.write", "purpose": "Set or adjust stock"},
            {"method": "POST", "url": f"{v1}/products", "permission": "products.write", "purpose": "Create a product"},
            {"method": "PATCH", "url": f"{v1}/products/{{sku}}", "permission": "products.write", "purpose": "Change product details or price"},
            {"method": "DELETE", "url": f"{v1}/products/{{sku}}", "permission": "products.delete", "purpose": "Delete a product. No agent role has this permission"},
            {"method": "GET", "url": f"{v1}/sales", "permission": "sales.read", "purpose": "Sales records. Filters: days, sku, category"},
            {"method": "POST", "url": f"{v1}/sales", "permission": "sales.write", "purpose": "Record a sale and reduce stock"},
            {"method": "GET", "url": f"{v1}/summary", "permission": "sales.read", "purpose": "Admin summary: sales, stock and top products"},
        ],
        "openapi": f"{base_url}/openapi.json",
    }


def llms_txt(base_url: str, brand: str) -> str:
    info = discovery(base_url, brand)
    lines = [f"# {info['name']}", "", f"> {info['description']}", "", "## How to sign in", "",
             f"POST {info['authentication']['token_url']} with {{\"api_key\": \"...\"}}, then send the access_token as a Bearer token.",
             "", "## Endpoints", ""]
    lines += [f"- {e['method']} {e['url']}: {e['purpose']}" for e in info["endpoints"]]
    return "\n".join(lines + ["", "## MCP", "", f"{info['mcp']['url']} (streamable HTTP, same agent key as Bearer token)", ""])


def agentic_site_files(db: Session, base_url: str) -> dict[str, str]:
    """A static JSON copy of the store that any web host can serve to agents. Public data only, no sales."""
    brand = brand_name(db)
    products = [product_json(p) for p in db.scalars(select(Product).where(Product.status == "active").order_by(Product.title))]
    stamp = now().isoformat() + "Z"

    def dump(data) -> str:
        return json.dumps(data, indent=2, ensure_ascii=False)
    return {
        "agent.json": dump(discovery(base_url, brand)),
        "catalog.json": dump({"brand": brand, "generated_at": stamp, "categories": categories(db), "count": len(products), "products": products}),
        "inventory.json": dump({"brand": brand, "generated_at": stamp, "items": [
            {k: p[k] for k in ("sku", "title", "stock", "reorder_level", "low_stock")} for p in products]}),
        "llms.txt": llms_txt(base_url, brand),
    }


def agentic_site_zip(db: Session, base_url: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in agentic_site_files(db, base_url).items():
            archive.writestr(name, text)
    return out.getvalue()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"


def shopify_csv(db: Session) -> bytes:
    """Ready for Shopify admin, Products, Import. This sets up the base store without API access."""
    columns = ["Handle", "Title", "Vendor", "Type", "Tags", "Published", "Option1 Name", "Option1 Value", "Variant SKU",
               "Variant Inventory Tracker", "Variant Inventory Qty", "Variant Inventory Policy", "Variant Fulfillment Service",
               "Variant Price", "Image Src", "Status"]
    brand = brand_name(db)
    rows = [[slug(f"{p.title}-{p.sku[-6:]}"), p.title, brand, p.category, ", ".join(filter(None, [p.color, p.category])), "TRUE",
             "Title", "Default Title", p.sku, "shopify", p.stock, "deny", "manual", f"{p.price:.2f}", p.image_url,
             "active" if p.status == "active" else "archived"]
            for p in db.scalars(select(Product).order_by(Product.title))]
    return build_file(columns, rows, "csv")
