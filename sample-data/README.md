# Sample files

| File | Try it on | Expected result |
|---|---|---|
| `sample_inventory.xlsx` | Products, Upload | 3 added, 4 updated |
| `sample_inventory_with_errors.csv` | Products, Upload | 1 updated, 3 rows reported with the reason |
| `sample_sales.csv` | Sales, Upload | 25 added. Upload it again and all 25 are skipped |
| `sample_products_feed.json` | `scripts/setup_brand.py --products-json` | Made-up brand with 6 products |
