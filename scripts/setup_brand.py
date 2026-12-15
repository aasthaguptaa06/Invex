#!/usr/bin/env python3
"""Reusable setup workflow: brand URL + database files in, base store + agentic JSON site out.

  python scripts/setup_brand.py https://blackberrys.com --replace --sample-numbers
  python scripts/setup_brand.py https://brand.com --replace --inventory stock.xlsx --sales sales.csv
  python scripts/setup_brand.py https://brand.com --replace --shopify     (also fills a Shopify store)

Writes output/<brand>/ with the Shopify import file and the static agentic site, and loads the Invex
database, so the live agentic API and MCP server serve the new brand straight away.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi import HTTPException  # noqa: E402

from app.brand import BrandError, agentic_site_files, normalise, pull_catalog, shopify_csv, slug  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.routers.admin import finish_setup  # noqa: E402
from app.security import Principal  # noqa: E402
from app.seed import migrate, seed  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", help="brand website, for example https://blackberrys.com")
    parser.add_argument("--name", default="", help="brand name (default: taken from the address)")
    parser.add_argument("--limit", type=int, default=100, help="most products to pull (default 100)")
    parser.add_argument("--inventory", type=Path, help=".xlsx or .csv with your stock, matched by SKU")
    parser.add_argument("--sales", type=Path, help=".xlsx or .csv with past sales")
    parser.add_argument("--replace", action="store_true", help="remove the current products and sales first")
    parser.add_argument("--sample-numbers", action="store_true", help="with --replace: add made-up stock and sales for a demo")
    parser.add_argument("--shopify", action="store_true", help="push to the store in SHOPIFY_STORE")
    parser.add_argument("--products-json", type=Path, help="use a saved products.json instead of fetching it")
    parser.add_argument("--base-url", default="http://localhost:8000", help="where this Invex server is reachable")
    parser.add_argument("--out", type=Path, default=ROOT / "output")
    args = parser.parse_args()

    migrate()
    seed()
    files = [(p.name, p.read_bytes()) if p else None for p in (args.inventory, args.sales)]
    try:
        if args.products_json:
            found = [normalise(i, args.url.rstrip("/")) for i in json.loads(args.products_json.read_text("utf-8"))["products"]]
            items = list({p.sku.lower(): p for p in found if p}.values())[:args.limit]
        else:
            items = pull_catalog(args.url, args.limit)
        with SessionLocal() as db:
            result = finish_setup(db, Principal(0, "setup script", "user", "admin", "setup"), args.base_url.rstrip("/"), items, args.url,
                                  args.name, args.replace, args.sample_numbers, args.shopify, *files)
            folder = args.out / slug(result["brand"])
            (folder / "agentic-site").mkdir(parents=True, exist_ok=True)
            (folder / "shopify-products.csv").write_bytes(shopify_csv(db))
            for name, text in agentic_site_files(db, args.base_url.rstrip("/")).items():
                (folder / "agentic-site" / name).write_text(text, encoding="utf-8")
    except BrandError as problem:
        sys.exit(f"Setup stopped: {problem}")
    except HTTPException as problem:
        sys.exit(f"Setup stopped: {problem.detail}")

    print(f"\n{result['brand']} is set up.\n")
    for step in result["steps"]:
        print(f"  {'FAILED ' if step.get('failed') else ''}{step['step']}: {step['detail']}")
        for error in step.get("errors", []):
            print(f"      {error}")
    print(f"\n  Files:      {folder}\n  Agent key:  {result['agent']['api_key']}  (shown once, role {result['agent']['role']})")
    print(f"  Agent site: {result['urls']['agentic_site']}\n  MCP:        {result['urls']['mcp']}\n")


if __name__ == "__main__":
    main()
