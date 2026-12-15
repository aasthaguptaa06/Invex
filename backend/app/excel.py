"""Excel and CSV import and export."""
import csv
import io
from datetime import datetime, timezone

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import MAX_UPLOAD_BYTES
from .models import Product, Sale, now
from .schemas import Filters, ProductIn, SaleIn
from .security import Principal, check, log
from .services import find_products, find_sales

INVENTORY_COLUMNS = ["sku", "title", "category", "color", "sizes", "price", "stock", "reorder_level", "status",
                     "image_url", "source_url"]
SALES_COLUMNS = ["order_id", "sku", "title", "category", "quantity", "unit_price", "channel", "sold_at"]
COLUMNS = {"inventory": INVENTORY_COLUMNS, "sales": SALES_COLUMNS}
ALIASES = {
    "name": "title", "product": "title", "product_name": "title", "product_title": "title",
    "product_sku": "sku", "item_code": "sku", "barcode": "sku", "type": "category", "product_type": "category",
    "colour": "color", "size": "sizes", "mrp": "price", "selling_price": "price",
    "qty": "stock", "quantity_in_stock": "stock", "inventory": "stock", "current_stock": "stock",
    "reorder_point": "reorder_level", "min_stock": "reorder_level", "image": "image_url",
    "order": "order_id", "order_no": "order_id", "date": "sold_at", "sale_date": "sold_at", "order_date": "sold_at",
}
MAX_ROWS = 10_000
RISKY = ("=", "+", "-", "@")  # spreadsheet apps would run text starting with these as a formula


# ---------- export ----------
def export_rows(db: Session, dataset: str, f: Filters, days: int | None) -> list[list]:
    if dataset == "inventory":
        rows, _ = find_products(db, f)
    else:
        rows, _ = find_sales(db, f, days)
    return [[getattr(r, c) for c in COLUMNS[dataset]] for r in rows]


def build_file(columns: list[str], rows: list[list], fmt: str, sheet: str = "Sheet1") -> bytes:
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(["'" + v if isinstance(v, str) and v.startswith(RISKY) else v for v in row])
        return out.getvalue().encode("utf-8-sig")
    book = Workbook()
    ws = book.active
    ws.title = sheet[:31]
    ws.append(columns)
    for r, row in enumerate(rows, start=2):
        for c, value in enumerate(row, start=1):
            cell = ws.cell(r, c, value)
            if isinstance(value, str):
                cell.data_type = "s"  # keeps long SKUs as text and never as a formula
                cell.number_format = "@"
    for i, name in enumerate(columns, start=1):
        head = ws.cell(1, i)
        head.font = Font(bold=True, color="FFFFFF")
        head.fill = PatternFill("solid", fgColor="1E3A34")
        longest = max([len(name)] + [len(str(row[i - 1] or "")) for row in rows[:200]])
        ws.column_dimensions[get_column_letter(i)].width = min(longest + 3, 48)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# ---------- import ----------
def read_table(filename: str, content: bytes) -> list[tuple[int, dict]]:
    """Returns (row number in the file, values) pairs with normalised column names."""
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 5 MB.")
    name = (filename or "").lower()
    if name.endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")
        table = list(csv.reader(io.StringIO(text)))
    elif name.endswith(".xlsx"):
        try:
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            table = []
            for row in book.worksheets[0].iter_rows(values_only=True):
                table.append(list(row))
                if len(table) > MAX_ROWS + 1:
                    break
        except Exception:
            raise HTTPException(422, "This file could not be opened as an Excel workbook.")
    else:
        raise HTTPException(422, "Upload a .xlsx or .csv file.")
    if not table:
        raise HTTPException(422, "The file is empty.")
    if len(table) > MAX_ROWS + 1:
        raise HTTPException(422, f"The file has more than {MAX_ROWS:,} rows. Split it up and try again.")
    head = []
    for cell in table[0]:
        key = str(cell or "").strip().lower().replace(" ", "_").replace("-", "_")
        head.append(ALIASES.get(key, key))
    rows = []
    for number, row in enumerate(table[1:], start=2):
        values = {h: v for h, v in zip(head, row) if h and v is not None and str(v).strip() != ""}
        if values:
            rows.append((number, values))
    return rows


def _text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return text[1:] if text[:1] == "'" and text[1:2] in RISKY else text


def _number(value, label: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        return float(str(value).replace(",", "").replace("₹", "").replace("Rs.", "").strip())
    except ValueError:
        raise ValueError(f"{label} '{value}' is not a number")


def _whole(value, label: str) -> int:
    number = _number(value, label)
    if number != int(number):
        raise ValueError(f"{label} '{value}' is not a whole number")
    return int(number)


def _date(value) -> datetime:
    if not isinstance(value, datetime):
        text = str(value).strip().replace("Z", "+00:00")
        for parse in (datetime.fromisoformat, lambda t: datetime.strptime(t, "%d-%m-%Y"),
                      lambda t: datetime.strptime(t, "%d/%m/%Y")):
            try:
                value = parse(text)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"sold_at '{text}' is not a date. Use YYYY-MM-DD or DD-MM-YYYY")
    if value.tzinfo:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _sku(values: dict) -> str:
    sku = _text(values.get("sku", ""))
    if not sku:
        raise ValueError("sku is missing")
    if "e+" in sku.lower() and sku.lower().replace("e+", "").replace(".", "").isdigit():
        raise ValueError(f"sku '{sku}' was shortened by the spreadsheet app. Format that column as text")
    return sku


def _why(error: Exception) -> str:
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        return f"{'.'.join(map(str, first['loc']))}: {first['msg']}"
    return str(error)


def import_file(db: Session, who: Principal, dataset: str, filename: str, content: bytes) -> dict:
    check(db, who, "data.import")
    rows = read_table(filename, content)
    result = (_import_inventory if dataset == "inventory" else _import_sales)(db, rows)
    log(db, who, f"{dataset}.import", f"{filename}: {result['created']} added, {result['updated']} updated, "
        f"{result['skipped']} skipped, {len(result['errors'])} with problems")
    db.commit()
    return {"dataset": dataset, "rows": len(rows), **result}


def _import_inventory(db: Session, rows: list) -> dict:
    known = {p.sku.lower(): p for p in db.scalars(select(Product))}
    result = {"created": 0, "updated": 0, "skipped": 0, "errors": []}
    if rows and not any("sku" in values for _, values in rows):
        raise HTTPException(422, "The file needs a 'sku' column. Download the template to see the layout.")
    for number, values in rows:
        try:
            sku = _sku(values)
            data = {c: _text(values[c]) for c in INVENTORY_COLUMNS if c in values and c not in ("sku", "price", "stock", "reorder_level")}
            if "price" in values:
                data["price"] = _number(values["price"], "price")
            for column in ("stock", "reorder_level"):
                if column in values:
                    data[column] = _whole(values[column], column)
            if "status" in data:
                data["status"] = data["status"].lower()
            product = known.get(sku.lower())
            if product:
                merged = {c: getattr(product, c) for c in INVENTORY_COLUMNS} | data
                clean = ProductIn(**merged)  # validate first, then touch the row
                for column in data:
                    setattr(product, column, getattr(clean, column))
                product.updated_at = now()
                result["updated"] += 1
            else:
                missing = [c for c in ("title", "price") if c not in data]
                if missing:
                    raise ValueError(f"{sku} is a new product, so it also needs {' and '.join(missing)}")
                product = Product(**ProductIn(sku=sku, **data).model_dump())
                db.add(product)
                known[sku.lower()] = product
                result["created"] += 1
        except (ValueError, ValidationError) as error:
            result["errors"].append({"row": number, "problem": _why(error)})
    return result


def _import_sales(db: Session, rows: list) -> dict:
    """Adds past sales. Current stock is left alone, because it already reflects them."""
    products = {p.sku.lower(): p for p in db.scalars(select(Product))}
    seen = set(db.scalars(select(Sale.order_id)))
    result = {"created": 0, "updated": 0, "skipped": 0, "errors": []}
    for number, values in rows:
        try:
            sku = _sku(values)
            product = products.get(sku.lower())
            if not product:
                raise ValueError(f"no product has the SKU {sku}")
            order_id = _text(values.get("order_id", ""))
            if not order_id:
                raise ValueError("order_id is missing")
            if order_id in seen:
                result["skipped"] += 1  # uploading the same file twice does not double the sales
                continue
            if "quantity" not in values and "stock" not in values:
                raise ValueError("quantity is missing")
            sold_at = _date(values["sold_at"]) if "sold_at" in values else now()
            if sold_at > now().replace(hour=23, minute=59, second=59):
                raise ValueError("sold_at is in the future")
            sale = SaleIn(
                sku=sku, order_id=order_id, channel=_text(values.get("channel", "Website")),
                quantity=_whole(values.get("quantity", values.get("stock")), "quantity"),  # "qty" maps to stock
                unit_price=_number(values.get("unit_price", values.get("price", product.price)), "unit_price"))
            db.add(Sale(product_id=product.id, sku=product.sku, title=product.title, category=product.category,
                        order_id=order_id, quantity=sale.quantity, unit_price=sale.unit_price,
                        channel=sale.channel, sold_at=sold_at))
            seen.add(order_id)
            result["created"] += 1
        except (ValueError, ValidationError) as error:
            result["errors"].append({"row": number, "problem": _why(error)})
    return result
