# Invex

Inventory management for a D2C fashion brand that people run by clicking or typing, and AI agents run through JSON and MCP. The demo store uses 60 real products from [Blackberrys](https://blackberrys.com).

![Overview page](docs/screenshots/overview.png)

## Live links

| | Link |
|---|---|
| Admin app | https://invex-foqk.onrender.com |
| Agentic JSON site | https://invex-foqk.onrender.com/agent |
| MCP server | https://invex-foqk.onrender.com/mcp |
| API reference | https://invex-foqk.onrender.com/docs |
| Demo video | ADD-VIDEO-LINK |

The site is on a free plan and sleeps when idle, so the first visit can take about a minute. `/mcp` is for MCP clients; a browser gets a 401 there because it sends no agent key.

## Demo logins

| Who | Login | Can do |
|---|---|---|
| Admin | `admin@invex.demo` / `invex123` | Everything |
| Inventory manager | `manager@invex.demo` / `invex123` | Products, stock, sales, files. No deleting |
| Analyst | `analyst@invex.demo` / `invex123` | Read, dashboards, downloads |
| Viewer agent | `invex_demo_viewer_key` | Read products and stock |
| Operator agent | `invex_demo_operator_key` | Also change products and stock, read and record sales. No deleting |

## What it does

- **Admin panel**: products, stock, sales, users, roles, activity log
- **Excel and CSV**: upload with row-by-row error messages, download with filters, templates
- **Ask Invex**: a prompt bar on every page for add, find, change, delete, upload, download and dashboards
- **Agentic site**: the store as JSON, with discovery at `/agent` and `/llms.txt`
- **MCP server**: 11 tools over HTTP or stdio
- **Roles for people and agents**, checked on the server, with blocked attempts logged
- **Brand setup**: a brand URL and your files in, a Shopify-ready store and its agentic version out

## How it fits together

![Architecture diagram](docs/architecture.png)

Clicks, prompts, agents and MCP tools all go through the same backend services, so the same role checks and stock rules apply to each. A prompt is first turned into a validated plan, and normal code runs that plan. The AI never touches the database. More in [docs/architecture.md](docs/architecture.md).

## Tech stack

React and Vite, FastAPI, SQLAlchemy and Alembic, SQLite or PostgreSQL, openpyxl, the official MCP Python SDK. Gemini reads free-form prompts, with a built-in parser as backup.

## Run it locally

You need Python 3.11 or newer and Node 22.12 or newer (20.19 also works).

**1. Backend** (also serves the MCP server at `/mcp`)

```bash
cp .env.example .env
cd backend
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

The first start creates the tables and loads the demo data.

On Windows PowerShell, if `activate` is blocked, skip it and run these instead:

```powershell
copy .env.example .env
cd backend
python -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
.\venv\Scripts\python -m uvicorn app.main:app --port 8000
```

**2. Frontend**, in a second terminal

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. If PowerShell blocks `npm`, use `npm.cmd`.

**3. MCP server** on its own, if you want it separate

```bash
pip install -r mcp-server/requirements.txt
python mcp-server/server.py --http      # http://localhost:8100/mcp
```

**Or everything at once with Docker**: `docker build -t invex . && docker run -p 8000:8000 invex`, then open http://localhost:8000.

Useful commands, from `backend/`:

```bash
python -m app.seed --reset                              # back to the demo data
pip install -r requirements-dev.txt && pytest           # run the tests
```

## Prompts to try

| | Prompt |
|---|---|
| Add | `Add product 'Linen Summer Shirt' in Casual Shirts, price 2499, stock 40, color White` |
| Find | `Show low stock products`, `List blazers above 8000`, `Show 5 cheapest t-shirts` |
| Change | `Set stock of 8909520548714 to 75`, `Increase price of blazers by 10%`, `Add 20 units to 8909520548714` |
| Delete | `Delete the red t-shirt` |
| Sell | `Record a sale of 2 units of 8909520548714 via Amazon` |
| Download | `Download the inventory as csv`, `Export sales for the last 30 days in excel` |
| Upload | Attach `sample-data/sample_inventory.xlsx` with the paperclip, then `Upload this inventory file` |
| Dashboard | `Create a sales dashboard for the last 90 days`, `Show revenue by channel for shirts`, `Inventory dashboard`, `Monthly sales trend for suits for the last 6 months` |
| Free wording (needs the LLM) | `make blazers a bit cheaper, around 5 percent`, `which items are about to run out?` |

Deletes and changes to several products show the list and wait for you to confirm.

**How prompts are read.** The live site uses Gemini. To use it locally, put a key from [Google AI Studio](https://aistudio.google.com/apikey) in `.env` as `LLM_API_KEY`. If the model is busy, set `LLM_MODEL` to another one, such as `gemini-flash-lite-latest`. Any OpenAI-compatible service works. Without a key, or when the LLM fails, a built-in parser reads the structured prompts above.

## Agent API

```bash
BASE=http://localhost:8000

# What is here and how to sign in
curl $BASE/agent

# Swap the agent key for a token
TOKEN=$(curl -s -X POST $BASE/agent/v1/auth/token -H "Content-Type: application/json" \
  -d '{"api_key":"invex_demo_operator_key"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['access_token'])")

# Read the catalog and low stock
curl "$BASE/agent/v1/catalog?category=Blazers&limit=3" -H "Authorization: Bearer $TOKEN"
curl "$BASE/agent/v1/inventory?low_stock=true" -H "Authorization: Bearer $TOKEN"

# Add five units
curl -X PATCH $BASE/agent/v1/inventory/8909520548714 -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"adjust_by":5}'

# Blocked: agents cannot delete (403)
curl -X DELETE $BASE/agent/v1/products/8909520548714 -H "Authorization: Bearer $TOKEN"
```

Every answer is `{"ok": true, "data": ..., "meta": ...}` or `{"ok": false, "error": {"code", "message"}}`.

## Connect an AI client over MCP

Copy an entry from [`mcp-server/mcp.json`](mcp-server/mcp.json) into your client, or test from the terminal:

```bash
python mcp-server/test_client.py http://localhost:8000/mcp invex_demo_operator_key
```

## Deploy

1. Push this repository to GitHub.
2. In [Render](https://render.com), choose New, Blueprint, pick the repository and apply. `render.yaml` does the rest.
3. Optional: under Environment, add `LLM_API_KEY` and `LLM_MODEL` for free-form prompts.

Render's free plan has no permanent disk, so changes go back to the demo data after a restart. To keep them, add a PostgreSQL address as `DATABASE_URL`.

## Repository

```
frontend/      Admin panel, prompt bar, dashboards
backend/       API, database models, migrations, Excel, roles, agent JSON, tests
mcp-server/    MCP server, sample mcp.json, test client
scripts/       Brand setup workflow
sample-data/   Files to try uploads with
docs/          Architecture, sign-in and roles, setup prompt
```

More: [architecture](docs/architecture.md), [sign-in and roles](docs/auth-rbac.md), [setup prompt](docs/setup-prompt.md).

## About the data

Product names, SKUs, prices and images are from Blackberrys' public product feed, December 2026, and belong to the brand. Stock levels and sales are made up for the demo. This is a student assessment project and is not connected to Blackberrys.
