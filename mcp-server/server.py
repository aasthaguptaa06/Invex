"""Invex MCP server. Lets an AI client (Claude, Cursor, VS Code...) work with the store through tools.

It holds no permissions of its own. Every tool call goes to the agentic JSON API with the caller's agent key,
so the API's role checks and activity log apply here too.

Two ways to run it:
  python server.py          stdio, for a client on the same computer. Set INVEX_AGENT_KEY.
  python server.py --http   streamable HTTP on port 8100. Clients send 'Authorization: Bearer <agent key>'.
The deployed Invex app also serves the HTTP version at /mcp.
"""
import hashlib
import os
import sys
import time
from typing import Literal
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

API_URL = os.getenv("INVEX_API_URL") or f"http://127.0.0.1:{os.getenv('PORT', '8000')}"
SOURCE = {"X-Invex-Source": "mcp"}
TRANSPORT = None  # set by the backend when it serves /mcp itself, so calls stay inside the process on any port


def api_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=API_URL, timeout=30, transport=TRANSPORT)


mcp = MCPServer(
    "Invex",
    instructions="Tools for a fashion brand's inventory. Find SKUs with search_products before changing anything. "
                 "Prices are in INR. If a tool answers 'not_allowed', this agent's role does not permit it: tell the person, do not retry.")


# ---------- signing in ----------
_tokens: dict[str, tuple[str, float]] = {}  # hash of agent key -> (access token, time to renew it)


class SignInError(Exception):
    pass


async def _token(key: str, fresh: bool = False) -> str:
    """Swaps an agent key for a short-lived access token and remembers it until shortly before it expires."""
    slot = hashlib.sha256(key.encode()).hexdigest()
    saved = _tokens.get(slot)
    if saved and not fresh and saved[1] > time.time():
        return saved[0]
    async with api_client() as client:
        reply = await client.post("/agent/v1/auth/token", json={"api_key": key}, headers=SOURCE)
    if reply.status_code != 200:
        _tokens.pop(slot, None)
        raise SignInError(reply.json()["error"]["message"])
    data = reply.json()["data"]
    if len(_tokens) > 1000:
        _tokens.clear()
    _tokens[slot] = (data["access_token"], time.time() + data["expires_in"] - 120)
    return data["access_token"]


def _key(ctx: Context) -> str:
    if ctx.headers is not None:  # HTTP: each request carries its own key
        header = ctx.headers.get("authorization", "")
        return header[7:].strip() if header.lower().startswith("bearer ") else ""
    return os.getenv("INVEX_AGENT_KEY", "")  # stdio: one key for the process


async def call(ctx: Context, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
    key = _key(ctx)
    if not key:
        raise ToolError("No agent key. Set INVEX_AGENT_KEY, or send 'Authorization: Bearer <agent key>'.")
    params = {k: v for k, v in (params or {}).items() if v is not None}
    body = {k: v for k, v in body.items() if v is not None} if body is not None else None
    try:
        for fresh in (False, True):  # a second try with a new token, in case the server restarted
            headers = {**SOURCE, "Authorization": f"Bearer {await _token(key, fresh)}"}
            async with api_client() as client:
                reply = await client.request(method, f"/agent/v1{path}", params=params, json=body, headers=headers)
            if reply.status_code != 401:
                break
    except SignInError as error:
        raise ToolError(str(error))
    except httpx.HTTPError as error:
        raise ToolError(f"The Invex API did not answer ({type(error).__name__}).")
    data = reply.json()
    if not data.get("ok"):
        raise ToolError(f"{data['error']['code']}: {data['error']['message']}")
    return {"data": data["data"], "meta": data["meta"]}


class KeyRequired:
    """Auth middleware for HTTP: nothing on /mcp is reachable without a valid agent key."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
            header = headers.get("authorization", "")
            message = "Send 'Authorization: Bearer <agent key>'."
            status = 401
            if header.lower().startswith("bearer "):
                try:
                    await _token(header[7:].strip())
                    return await self.app(scope, receive, send)
                except SignInError as error:
                    message = str(error)
                except httpx.HTTPError:
                    status, message = 503, "The Invex API did not answer."
            reply = JSONResponse({"ok": False, "error": {"code": "not_signed_in", "message": message}}, status,
                                 headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)
            return await reply(scope, receive, send)
        await self.app(scope, receive, send)


def http_app():
    # Host checks protect unauthenticated local servers. Here every request needs a key, and the public host name varies.
    open_host = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return KeyRequired(mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=open_host))


# ---------- tools ----------
def path_sku(sku: str) -> str:
    return quote(sku.strip(), safe="")


@mcp.tool()
async def who_am_i(ctx: Context) -> dict:
    """Show this agent's name, role and permissions."""
    return await call(ctx, "GET", "/me")


@mcp.tool()
async def search_products(ctx: Context, search: str | None = None, category: str | None = None, color: str | None = None,
                          min_price: float | None = None, max_price: float | None = None,
                          sort: Literal["title", "price_asc", "price_desc", "stock_asc", "stock_desc", "newest"] = "title",
                          page: int = 1, limit: int = 20) -> dict:
    """Search the catalog. Returns SKU, title, category, price and stock. `search` matches words in the title, SKU or colour."""
    return await call(ctx, "GET", "/catalog", {"search": search, "category": category, "color": color, "min_price": min_price,
                                               "max_price": max_price, "sort": sort, "page": page, "limit": limit})


@mcp.tool()
async def get_product(ctx: Context, sku: str) -> dict:
    """Get one product by its exact SKU."""
    return await call(ctx, "GET", f"/catalog/{path_sku(sku)}")


@mcp.tool()
async def list_low_stock(ctx: Context, limit: int = 50) -> dict:
    """List products at or below their reorder level, lowest stock first."""
    return await call(ctx, "GET", "/inventory", {"low_stock": "true", "status": "active", "limit": limit})


@mcp.tool()
async def update_stock(ctx: Context, sku: str, set_to: int | None = None, adjust_by: int | None = None,
                       reorder_level: int | None = None) -> dict:
    """Change a product's stock. Use set_to for an exact count, or adjust_by to add (or remove, if negative) units."""
    return await call(ctx, "PATCH", f"/inventory/{path_sku(sku)}",
                      body={"stock": set_to, "adjust_by": adjust_by, "reorder_level": reorder_level})


@mcp.tool()
async def create_product(ctx: Context, title: str, price: float, category: str, stock: int = 0, color: str = "", sizes: str = "",
                         sku: str = "", reorder_level: int = 10) -> dict:
    """Add a product. Leave sku empty to generate one. sizes is a comma separated list."""
    return await call(ctx, "POST", "/products", body={"title": title, "price": price, "category": category, "stock": stock,
                                                      "color": color, "sizes": sizes, "sku": sku, "reorder_level": reorder_level})


@mcp.tool()
async def update_product(ctx: Context, sku: str, title: str | None = None, price: float | None = None, category: str | None = None,
                         color: str | None = None, status: Literal["active", "archived"] | None = None) -> dict:
    """Change a product's details or price. Only the fields you pass are changed."""
    return await call(ctx, "PATCH", f"/products/{path_sku(sku)}",
                      body={"title": title, "price": price, "category": category, "color": color, "status": status})


@mcp.tool()
async def delete_product(ctx: Context, sku: str) -> dict:
    """Delete a product for good. Agent roles do not normally have this permission; use update_product to archive instead."""
    return await call(ctx, "DELETE", f"/products/{path_sku(sku)}")


@mcp.tool()
async def record_sale(ctx: Context, sku: str, quantity: int = 1, channel: str = "Website", unit_price: float | None = None) -> dict:
    """Record a sale and take the units out of stock."""
    return await call(ctx, "POST", "/sales", body={"sku": sku, "quantity": quantity, "channel": channel, "unit_price": unit_price})


@mcp.tool()
async def list_sales(ctx: Context, days: int = 30, sku: str | None = None, category: str | None = None, limit: int = 20) -> dict:
    """List recent sales, newest first. meta holds the totals for the whole period."""
    return await call(ctx, "GET", "/sales", {"days": days, "sku": sku, "category": category, "limit": limit})


@mcp.tool()
async def store_summary(ctx: Context, days: int = 30, group_by: Literal["category", "product", "channel"] = "category") -> dict:
    """Revenue, units, orders, stock value and low stock count, with revenue split by category, product or channel."""
    return await call(ctx, "GET", "/summary", {"days": days, "group_by": group_by})


if __name__ == "__main__":
    if "--http" in sys.argv:
        import uvicorn
        uvicorn.run(http_app(), host="0.0.0.0", port=int(os.getenv("MCP_PORT", "8100")))
    else:
        mcp.run()
