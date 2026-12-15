# Brand setup: reusable prompt and workflow

**In:** a brand URL, the Invex backend, and optionally your inventory and sales files.
**Out:** the base e-commerce site (on Shopify) and its agentic version (JSON, plus MCP).

There are three ways to run the same workflow.

## 1. The reusable prompt

Paste this into an AI coding agent that can run commands, such as Claude Code or Cursor, with this repository open. Replace the four values at the top.

```text
Set up a brand in Invex and give me both the base store and its agentic JSON version.

BRAND_URL: https://blackberrys.com
BRAND_NAME: Blackberrys
INVENTORY_FILE: sample-data/sample_inventory.xlsx     (or "none")
SALES_FILE: sample-data/sample_sales.csv              (or "none")

Work from the repository root and follow these steps in order. Stop and tell me if a step fails.

1. PREPARE. Install backend/requirements.txt if needed. Create .env from .env.example if it is missing, with a new
   random JWT_SECRET. Never print or commit secrets.
2. CHECK. Open BRAND_URL/products.json?limit=1. If it is not a JSON product feed, stop and tell me this brand needs an
   inventory file instead.
3. ASK before replacing: this removes the current products and sales in the Invex database. Wait for my yes.
4. RUN:
     python scripts/setup_brand.py BRAND_URL --name "BRAND_NAME" --replace
   Add --inventory INVENTORY_FILE and --sales SALES_FILE when they are not "none".
   Add --sample-numbers only if I have no files and want demo data.
   Add --shopify only if SHOPIFY_STORE and SHOPIFY_ADMIN_TOKEN are set in .env.
5. BASE STORE. If --shopify ran, list any products Shopify refused. If not, give me the path of
   output/<brand>/shopify-products.csv and tell me to use Shopify admin > Products > Import.
6. AGENTIC SITE. Start the backend (cd backend && uvicorn app.main:app --port 8000) and check, with the agent key the
   script printed:
     - GET /agent returns the endpoint list with the brand's name
     - POST /agent/v1/auth/token accepts the key
     - GET /agent/v1/catalog returns products as JSON
     - PATCH /agent/v1/inventory/<any sku> is refused with 403, because this key is read-only
     - python mcp-server/test_client.py http://localhost:8000/mcp <key> lists the tools
7. REPORT in a short table: products loaded, rows skipped and why, the base store file or link, the agentic URL, the
   MCP URL, and the result of each check. Do not claim a check passed unless you ran it.
```

## 2. The script

```bash
python scripts/setup_brand.py https://blackberrys.com --replace --sample-numbers
python scripts/setup_brand.py https://brand.com --name "Brand" --replace --inventory stock.xlsx --sales sales.csv
python scripts/setup_brand.py https://brand.com --replace --shopify
```

To try it without internet access, use the small made-up feed in this repository:

```bash
python scripts/setup_brand.py https://example.com --name "Northloom" --replace --sample-numbers --products-json sample-data/sample_products_feed.json
```

## 3. The admin panel

Sign in as Admin, open **Brand setup**, enter the URL, attach your files and choose **Set up store**.

## What it does

| Step | Result |
|---|---|
| Pull the catalog | Reads `<brand>/products.json`, the public feed of Shopify stores: title, type, colour, sizes, price, image, SKU |
| Load the database | Adds or updates products by SKU |
| Apply your files | The inventory file sets stock and prices; the sales file adds past orders |
| Base store | `output/<brand>/shopify-products.csv` for Shopify's product import, or a direct push with `--shopify` |
| Agentic version | Live at `/agent` and `/agent/v1`, at `/mcp` for MCP, and as static files in `output/<brand>/agentic-site/` |
| Agent login | Creates a read-only agent for the brand and prints its key once |

Running it twice updates products instead of duplicating them.

## Shopify keys

Create an app for your store with the `write_products`, `write_inventory` and `read_locations` scopes, then put `SHOPIFY_STORE` and `SHOPIFY_ADMIN_TOKEN` in `.env`.

## Limits

- Automatic import needs a Shopify-based brand. For others, such as Nike, upload an inventory file instead.
- Stock and sales figures are private to a brand, so `--sample-numbers` makes them up. Those orders are numbered `SAMPLE-...`.
- Use a brand's catalog for demos and assessments only, unless you have its permission.
