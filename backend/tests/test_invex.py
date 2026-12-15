import io

import pytest
from openpyxl import Workbook, load_workbook

from app import brand
from app.db import SessionLocal

BELT = "8909520548714"
VIEWER, OPERATOR = "invex_demo_viewer_key", "invex_demo_operator_key"


def say(client, who, text, **kw):
    return client.post("/api/prompt", data={"prompt": text}, headers=who, **kw)


def stock(client, who, sku=BELT):
    return client.get("/api/products", params={"sku": sku}, headers=who).json()["rows"][0]["stock"]


def xlsx(*rows):
    book, out = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(out)
    return out.getvalue()


# ---------- human login and roles ----------
def test_login_and_wrong_password(client, admin):
    assert client.get("/api/auth/me", headers=admin).json()["user"]["role"] == "admin"
    assert client.post("/api/auth/login", json={"email": "admin@invex.demo", "password": "nope"}).status_code == 401
    assert client.get("/api/products").status_code == 401


@pytest.mark.parametrize("who,method,path,body,status", [
    ("analyst", "get", "/api/products", None, 200),
    ("analyst", "patch", f"/api/products/{BELT}", {"stock": 1}, 403),
    ("analyst", "post", "/api/sales", {"sku": BELT}, 403),
    ("analyst", "get", "/api/users", None, 403),
    ("manager", "patch", f"/api/products/{BELT}", {"stock": 1}, 200),
    ("manager", "delete", f"/api/products/{BELT}", None, 403),
    ("manager", "get", "/api/agents", None, 403),
    ("manager", "get", "/api/activity", None, 403),
    ("admin", "delete", f"/api/products/{BELT}", None, 200),
])
def test_role_matrix(client, request, who, method, path, body, status):
    kw = {"json": body} if body else {}
    assert getattr(client, method)(path, headers=request.getfixturevalue(who), **kw).status_code == status


def test_disabled_user_loses_access_at_once(client, admin, analyst):
    users = client.get("/api/users", headers=admin).json()
    analyst_id = next(u["id"] for u in users if u["role"] == "analyst")
    assert client.patch(f"/api/users/{analyst_id}", json={"active": False}, headers=admin).status_code == 200
    assert client.get("/api/products", headers=analyst).status_code == 401


# ---------- products and sales ----------
def test_product_crud_and_validation(client, admin):
    made = client.post("/api/products", json={"title": "Test Tee", "price": 500, "sku": "T-1"}, headers=admin)
    assert made.status_code == 201
    assert client.post("/api/products", json={"title": "Again", "price": 1, "sku": "t-1"}, headers=admin).status_code == 409
    assert client.post("/api/products", json={"title": "Bad", "price": -1}, headers=admin).status_code == 422
    assert client.patch("/api/products/T-1", json={"price": 650}, headers=admin).json()["price"] == 650
    assert client.delete("/api/products/T-1", headers=admin).status_code == 200


def test_sale_reduces_stock_and_cannot_oversell(client, admin):
    client.patch(f"/api/products/{BELT}", json={"stock": 3}, headers=admin)
    assert client.post("/api/sales", json={"sku": BELT, "quantity": 2}, headers=admin).status_code == 201
    assert stock(client, admin) == 1
    assert client.post("/api/sales", json={"sku": BELT, "quantity": 2}, headers=admin).status_code == 422
    assert stock(client, admin) == 1


def test_sales_survive_deleting_the_product(client, admin):
    client.post("/api/sales", json={"sku": BELT}, headers=admin) if stock(client, admin) else None
    before = client.get("/api/sales", headers=admin).json()["total"]
    client.delete(f"/api/products/{BELT}", headers=admin)
    assert client.get("/api/sales", headers=admin).json()["total"] == before


# ---------- Excel ----------
@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_export_then_import_changes_nothing(client, admin, fmt):
    file = client.get(f"/api/export/inventory?format={fmt}", headers=admin).content
    before = client.get("/api/products?limit=200", headers=admin).json()["rows"]
    result = client.post("/api/import/inventory", files={"file": (f"x.{fmt}", file)}, headers=admin).json()
    after = client.get("/api/products?limit=200", headers=admin).json()["rows"]
    assert (result["created"], result["updated"], result["errors"]) == (0, 60, [])
    assert [{**p, "updated_at": 0} for p in before] == [{**p, "updated_at": 0} for p in after]


def test_import_reports_bad_rows_and_keeps_good_ones(client, admin):
    file = xlsx(["SKU", "Product Name", "Price", "Qty"], [int(BELT), None, None, 77], ["N-1", "New One", "1,299", 5],
                ["N-2", None, 10, 1], ["N-3", "Bad", "abc", 1], ["8.90952E+12", "Broken", 1, 1], ["N-4", "Neg", 5, -2])
    result = client.post("/api/import/inventory", files={"file": ("x.xlsx", file)}, headers=admin).json()
    assert (result["created"], result["updated"]) == (1, 1)
    assert [e["row"] for e in result["errors"]] == [4, 5, 6, 7]
    assert stock(client, admin) == 77


def test_same_sales_file_twice_is_not_counted_twice(client, admin):
    file = ("s.csv", b"order_id,sku,quantity,unit_price,channel,sold_at\nA1," + BELT.encode() + b",2,1499,Amazon,2026-01-05\n")
    first = client.post("/api/import/sales", files={"file": file}, headers=admin).json()
    second = client.post("/api/import/sales", files={"file": file}, headers=admin).json()
    assert (first["created"], second["created"], second["skipped"]) == (1, 0, 1)


def test_exports_cannot_carry_formulas(client, admin):
    client.post("/api/products", json={"title": "=1+1", "price": 1, "sku": "F-1"}, headers=admin)
    book = load_workbook(io.BytesIO(client.get("/api/export/inventory?sku=F-1", headers=admin).content))
    assert book.active["B2"].data_type == "s"
    assert "'=1+1" in client.get("/api/export/inventory?sku=F-1&format=csv", headers=admin).text


# ---------- prompts ----------
def test_prompt_crud(client, admin):
    made = say(client, admin, "Add product 'Prompt Shirt' in Casual Shirts, price 2499, stock 40, color White").json()["rows"][0]
    assert (made["category"], made["price"], made["stock"]) == ("Casual Shirts", 2499, 40)
    assert say(client, admin, f"Set stock of {made['sku']} to 12").json()["rows"][0]["stock"] == 12
    assert say(client, admin, "find prompt shirt").json()["total"] == 1
    ask = say(client, admin, f"delete {made['sku']}").json()
    assert ask["type"] == "confirm"
    done = client.post("/api/prompt/confirm", json={"plan": ask["plan"], "total": ask["total"]}, headers=admin).json()
    assert done["message"] == "Deleted 1 product."
    assert say(client, admin, f"show {made['sku']}").json()["total"] == 0


def test_bulk_edit_waits_for_confirmation(client, admin):
    before = client.get("/api/products?category=Blazers", headers=admin).json()["rows"]
    ask = say(client, admin, "increase price of blazers by 10%").json()
    assert ask["type"] == "confirm" and ask["total"] == len(before)
    assert client.get("/api/products?category=Blazers", headers=admin).json()["rows"] == before
    # a stale count means the data moved on since the preview, so it asks again
    assert client.post("/api/prompt/confirm", json={"plan": ask["plan"], "total": 1}, headers=admin).json()["type"] == "confirm"
    done = client.post("/api/prompt/confirm", json={"plan": ask["plan"], "total": ask["total"]}, headers=admin).json()
    assert [p["price"] for p in done["rows"]] == [round(p["price"] * 1.1, 2) for p in before]


@pytest.mark.parametrize("text", ["delete blue widget", "delete products", "delete the 3 cheapest shirts", "hello",
                                  "increase price by 10%", "delete all shirts except black", "drop table products"])
def test_unclear_prompts_change_nothing(client, admin, text):
    assert say(client, admin, text).json()["type"] == "help"


def test_prompt_respects_roles(client, analyst, manager):
    assert say(client, analyst, f"set stock of {BELT} to 5").status_code == 403
    assert say(client, manager, f"delete {BELT}").status_code == 403
    plan = {"action": "delete_products", "filters": {"sku": BELT}}
    assert client.post("/api/prompt/confirm", json={"plan": plan, "total": 1}, headers=manager).status_code == 403


def test_prompt_files(client, admin):
    link = say(client, admin, "download low stock products as csv").json()
    assert client.get(link["url"], headers=admin).text.count("\n") > 2
    assert say(client, admin, "upload inventory").json()["type"] == "needs_file"
    file = {"file": ("stock.xlsx", xlsx(["sku", "stock"], [BELT, 61]))}
    assert say(client, admin, "upload this inventory file", files=file).json()["result"]["updated"] == 1
    assert stock(client, admin) == 61


def test_prompt_dashboard_matches_the_sales(client, admin):
    shown = say(client, admin, "revenue by category last 30 days").json()
    widgets = {w["title"]: w for w in shown["dashboard"]["widgets"]}
    total = client.get("/api/sales?days=30", headers=admin).json()["revenue"]
    assert widgets["Revenue"]["value"] == pytest.approx(total)
    assert sum(p["value"] for p in widgets["Revenue by category"]["points"]) == pytest.approx(total)
    saved = client.post("/api/dashboards", json={"name": "Mine", "spec": shown["spec"]}, headers=admin).json()
    assert client.get(f"/api/dashboards/{saved['id']}", headers=admin).json()["dashboard"]["widgets"]


# ---------- agents ----------
def test_agent_login_and_json(client, agent):
    assert client.get("/agent").json()["endpoints"]
    assert client.get("/agent/v1/catalog").status_code == 401
    assert client.post("/agent/v1/auth/token", json={"api_key": "invex_wrong_key"}).status_code == 401
    body = client.get("/agent/v1/catalog?limit=5", headers=agent(VIEWER)).json()
    assert body["ok"] and len(body["data"]) == 5 and body["meta"]["total"] == 60


def test_agent_roles(client, agent, admin):
    viewer, operator = agent(VIEWER), agent(OPERATOR)
    assert client.patch(f"/agent/v1/inventory/{BELT}", json={"stock": 9}, headers=viewer).status_code == 403
    assert client.get("/agent/v1/sales", headers=viewer).status_code == 403
    assert client.patch(f"/agent/v1/inventory/{BELT}", json={"stock": 9}, headers=operator).json()["data"]["stock"] == 9
    blocked = client.delete(f"/agent/v1/products/{BELT}", headers=operator)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "not_allowed"
    assert client.get("/api/activity?blocked=true", headers=admin).json()["total"] == 3


def test_tokens_do_not_cross_over(client, agent, admin):
    assert client.get("/api/products", headers=agent(OPERATOR)).status_code == 401
    assert client.get("/agent/v1/catalog", headers=admin).status_code == 401


def test_revoked_agent_is_locked_out_at_once(client, agent, admin):
    token = agent(OPERATOR)
    ids = {a["name"]: a["id"] for a in client.get("/api/agents", headers=admin).json()}
    client.patch(f"/api/agents/{ids['Demo operator agent']}", json={"active": False}, headers=admin)
    assert client.get("/agent/v1/catalog", headers=token).status_code == 401


def test_mcp_needs_a_key(client):
    assert client.post("/mcp", json={}).status_code == 401


def test_mcp_tools_work_and_respect_roles(client):
    def rpc(method, params, key=OPERATOR):
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}
        return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers=headers).json()["result"]

    assert len(rpc("tools/list", {})["tools"]) == 11
    changed = rpc("tools/call", {"name": "update_stock", "arguments": {"sku": BELT, "set_to": 42}})
    assert not changed.get("isError") and '"stock": 42' in changed["content"][0]["text"]
    for key, tool, arguments in ((OPERATOR, "delete_product", {"sku": BELT}), (VIEWER, "update_stock", {"sku": BELT, "set_to": 1})):
        blocked = rpc("tools/call", {"name": tool, "arguments": arguments}, key)
        assert blocked["isError"] and "not_allowed" in blocked["content"][0]["text"]


# ---------- brand setup ----------
FEED = {"products": [
    {"id": 1, "title": "Canvas Tote", "handle": "canvas-tote", "product_type": "BAGS", "options": [{"name": "Colour"}, {"name": "Size"}],
     "variants": [{"sku": "TOTE-1", "price": "999.00", "option1": "Natural", "option2": "S"}, {"sku": "TOTE-2", "price": "999.00", "option1": "Natural", "option2": "L"}],
     "images": [{"src": "https://cdn.example.com/tote.jpg"}]},
    {"id": 2, "title": "Cap", "handle": "cap", "product_type": "", "options": [{"name": "Title"}], "variants": [{"sku": "", "price": "499"}], "images": []},
]}


def test_brand_setup(client, admin, monkeypatch):
    monkeypatch.setattr(brand, "_get_json", lambda url, guard: FEED if "page=1" in url else {"products": []})
    files = {"inventory": ("stock.csv", b"sku,stock\nTOTE-1,33\n")}
    reply = client.post("/api/setup/brand", data={"url": "https://www.newbrand.com", "replace": "true"}, files=files, headers=admin)
    assert reply.status_code == 200, reply.text
    rows = {p["sku"]: p for p in client.get("/api/products", headers=admin).json()["rows"]}
    assert rows["TOTE-1"]["stock"] == 33 and rows["TOTE-1"]["sizes"] == ["S", "L"] and rows["TOTE-1"]["category"] == "Bags"
    assert rows["cap"]["category"] == "Uncategorised"
    key = reply.json()["agent"]["api_key"]
    token = client.post("/agent/v1/auth/token", json={"api_key": key}).json()["data"]["access_token"]
    catalog = client.get("/agent/v1/catalog", headers={"Authorization": f"Bearer {token}"}).json()
    assert catalog["meta"]["brand"] == "Newbrand" and catalog["meta"]["total"] == 2
    assert "Canvas Tote" in client.get("/api/setup/shopify.csv", headers=admin).text
    assert client.get("/api/setup/agentic-site.zip", headers=admin).content[:2] == b"PK"


@pytest.mark.parametrize("url", ["http://example.com", "https://127.0.0.1", "https://localhost", "https://169.254.169.254", "https://10.0.0.5"])
def test_brand_setup_refuses_private_addresses(url):
    with pytest.raises(brand.BrandError):
        brand._check_public(url)


def test_sample_numbers_are_labelled(client):
    from app.models import Sale
    with SessionLocal() as db:
        assert all(s.order_id.startswith("SAMPLE-") for s in db.query(Sale).limit(20))
