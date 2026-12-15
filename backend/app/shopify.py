"""Optional: creates the base e-commerce site by pushing the catalog to a Shopify store (Admin GraphQL API)."""
import os
import re

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .brand import BrandError, brand_name, slug
from .models import Product

STORE = os.getenv("SHOPIFY_STORE", "").strip()  # your-store.myshopify.com
TOKEN = os.getenv("SHOPIFY_ADMIN_TOKEN", "").strip()  # needs write_products, write_inventory and read_locations
VERSION = os.getenv("SHOPIFY_API_VERSION", "2026-10").strip()

MUTATION = """
mutation push($input: ProductSetInput!, $identifier: ProductSetIdentifiers) {
  productSet(synchronous: true, input: $input, identifier: $identifier) {
    product { id handle }
    userErrors { field message }
  }
}"""


def configured() -> bool:
    return bool(STORE and TOKEN)


def _call(client: httpx.Client, query: str, variables: dict | None = None) -> dict:
    try:
        reply = client.post(f"https://{STORE}/admin/api/{VERSION}/graphql.json", json={"query": query, "variables": variables or {}})
        reply.raise_for_status()
        body = reply.json()
    except (httpx.HTTPError, ValueError) as error:
        raise BrandError(f"Shopify did not accept the request ({type(error).__name__}). Check SHOPIFY_STORE and SHOPIFY_ADMIN_TOKEN.")
    if body.get("errors"):
        raise BrandError(f"Shopify answered: {str(body['errors'])[:300]}")
    return body["data"]


def push_catalog(db: Session, limit: int = 100) -> dict:
    if not configured():
        raise BrandError("Set SHOPIFY_STORE and SHOPIFY_ADMIN_TOKEN to push to Shopify.")
    if not re.fullmatch(r"[a-z0-9-]+\.myshopify\.com", STORE):
        raise BrandError("SHOPIFY_STORE must look like your-store.myshopify.com")
    brand, pushed, problems = brand_name(db), 0, []
    with httpx.Client(timeout=40, headers={"X-Shopify-Access-Token": TOKEN}) as client:
        locations = _call(client, "{ locations(first: 1) { nodes { id } } }")["locations"]["nodes"]
        for p in db.scalars(select(Product).where(Product.status == "active").order_by(Product.title).limit(limit)):
            variant = {"optionValues": [{"optionName": "Title", "name": "Default Title"}], "price": f"{p.price:.2f}",
                       "sku": p.sku, "inventoryItem": {"tracked": True}}
            if locations:
                variant["inventoryQuantities"] = [{"locationId": locations[0]["id"], "name": "available", "quantity": p.stock}]
            handle = slug(f"{p.title}-{p.sku[-6:]}")
            product = {"title": p.title, "handle": handle, "vendor": brand, "productType": p.category, "status": "ACTIVE",
                       "productOptions": [{"name": "Title", "values": [{"name": "Default Title"}]}], "variants": [variant]}
            if p.image_url:
                product["files"] = [{"originalSource": p.image_url, "contentType": "IMAGE", "alt": p.title}]
            # Identifying by handle makes a second run update products instead of duplicating them.
            result = _call(client, MUTATION, {"input": product, "identifier": {"handle": handle}})["productSet"]
            if result["userErrors"]:
                problems.append({"sku": p.sku, "problem": result["userErrors"][0]["message"]})
            else:
                pushed += 1
    return {"store": f"https://{STORE}", "pushed": pushed, "problems": problems}
