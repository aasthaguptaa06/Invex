"""Validated shapes shared by the UI API, the prompt layer, the agent API and MCP."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProductIn(Strict):
    sku: str = Field("", max_length=80, description="Leave empty to generate one")
    title: str = Field(min_length=1, max_length=250)
    category: str = Field("Uncategorised", min_length=1, max_length=120)
    color: str = Field("", max_length=80)
    sizes: str = Field("", max_length=250)
    price: float = Field(ge=0, le=10_000_000, allow_inf_nan=False)
    stock: int = Field(0, ge=0, le=10_000_000)
    reorder_level: int = Field(10, ge=0, le=10_000_000)
    status: Literal["active", "archived"] = "active"
    image_url: str = Field("", max_length=1000)
    source_url: str = Field("", max_length=1000)

    @field_validator("image_url", "source_url")
    @classmethod
    def only_web_links(cls, value: str) -> str:
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("must start with https:// or http://")
        return value


class ProductChanges(Strict):
    title: str | None = Field(None, min_length=1, max_length=250)
    category: str | None = Field(None, min_length=1, max_length=120)
    color: str | None = Field(None, max_length=80)
    sizes: str | None = Field(None, max_length=250)
    price: float | None = Field(None, ge=0, le=10_000_000, allow_inf_nan=False)
    price_percent: float | None = Field(None, ge=-100, le=1000, description="10 raises the price by 10%, -10 cuts it")
    price_delta: float | None = Field(None, ge=-10_000_000, le=10_000_000)
    stock: int | None = Field(None, ge=0, le=10_000_000)
    stock_delta: int | None = Field(None, ge=-10_000_000, le=10_000_000, description="Units to add, or remove if negative")
    reorder_level: int | None = Field(None, ge=0, le=10_000_000)
    status: Literal["active", "archived"] | None = None
    image_url: str | None = Field(None, max_length=1000)

    @field_validator("image_url")
    @classmethod
    def only_web_links(cls, value: str | None) -> str | None:
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("must start with https:// or http://")
        return value

    def given(self) -> dict:
        return self.model_dump(exclude_none=True)


class SaleIn(Strict):
    sku: str = Field(min_length=1, max_length=80)
    quantity: int = Field(1, ge=1, le=100_000)
    unit_price: float | None = Field(None, ge=0, le=10_000_000, allow_inf_nan=False,
                                     description="Defaults to the product's price")
    channel: str = Field("Website", min_length=1, max_length=60)
    order_id: str = Field("", max_length=80)


class Filters(Strict):
    """Which products (or which products' sales) something applies to. All conditions must hold."""
    sku: str | None = None
    search: str | None = Field(None, description="Words that must all appear in the title, SKU, colour or category")
    categories: list[str] | None = None
    color: str | None = None
    status: Literal["active", "archived"] | None = None
    low_stock: bool | None = Field(None, description="Stock at or below the reorder level")
    out_of_stock: bool | None = None
    min_price: float | None = None
    max_price: float | None = None
    min_stock: int | None = None
    max_stock: int | None = None

    def given(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v not in (None, "", [], False)}


Sort = Literal["title", "price_asc", "price_desc", "stock_asc", "stock_desc", "newest"]


class Widget(Strict):
    title: str = Field(max_length=120)
    type: Literal["kpi", "bar", "line", "table"]
    metric: Literal["revenue", "units", "orders", "avg_order_value",
                    "stock_units", "stock_value", "low_stock", "product_count"]
    group_by: Literal["none", "day", "week", "month", "category", "product", "color", "channel"] = "none"
    limit: int = Field(10, ge=1, le=50)


class DashboardSpec(Strict):
    title: str = Field("Dashboard", max_length=160)
    days: int = Field(30, ge=1, le=730)
    filters: Filters = Filters()
    widgets: list[Widget] = Field(min_length=1, max_length=12)


class Plan(Strict):
    """What a text prompt was understood to mean. Nothing runs until this validates."""
    action: Literal["create_product", "list_products", "update_products", "delete_products",
                    "record_sale", "list_sales", "export", "import", "dashboard"]
    filters: Filters = Filters()
    apply_to_all: bool = False
    changes: ProductChanges | None = None
    product: ProductIn | None = None
    sale: SaleIn | None = None
    dashboard: DashboardSpec | None = None
    dataset: Literal["inventory", "sales"] = "inventory"
    format: Literal["xlsx", "csv"] = "xlsx"
    days: int | None = Field(None, ge=1, le=730)
    sort: Sort = "title"
    limit: int = Field(25, ge=1, le=200)


def product_json(p) -> dict:
    return {
        "sku": p.sku, "title": p.title, "category": p.category, "color": p.color,
        "sizes": [s.strip() for s in p.sizes.split(",") if s.strip()],
        "price": round(p.price, 2), "currency": "INR",
        "stock": p.stock, "reorder_level": p.reorder_level, "low_stock": p.stock <= p.reorder_level,
        "status": p.status, "image_url": p.image_url, "source_url": p.source_url,
        "updated_at": iso(p.updated_at),
    }


def sale_json(s) -> dict:
    return {
        "order_id": s.order_id, "sku": s.sku, "title": s.title, "category": s.category,
        "quantity": s.quantity, "unit_price": round(s.unit_price, 2),
        "total": round(s.quantity * s.unit_price, 2), "currency": "INR",
        "channel": s.channel, "sold_at": iso(s.sold_at),
    }


def iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None
