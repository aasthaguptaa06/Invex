"""Invex server: admin API, agentic JSON site, MCP endpoint and (when built) the admin panel itself."""
import importlib.util
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import CORS_ORIGINS, ROOT_DIR, SEED_ON_START
from .routers import admin, agent, auth
from .seed import migrate, seed


def _load_mcp():
    spec = importlib.util.spec_from_file_location("invex_mcp_server", ROOT_DIR / "mcp-server" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mcp_server = _load_mcp()
mcp_app = mcp_server.http_app()


@asynccontextmanager
async def lifespan(_: FastAPI):
    if SEED_ON_START:
        migrate()
        seed()
    async with mcp_server.mcp.session_manager.run():
        yield


app = FastAPI(title="Invex", version="1.0", lifespan=lifespan,
              description="Agentic e-commerce admin and inventory management. Start with `/agent` if you are an AI agent.")
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(agent.router)


@app.get("/health", tags=["Status"])
def health():
    return {"status": "ok"}


# ---------- one error shape everywhere: {"ok": false, "error": {"code", "message"}} ----------
def problem(status: int, message: str) -> JSONResponse:
    code = {401: "not_signed_in", 403: "not_allowed", 404: "not_found", 409: "conflict", 413: "too_large",
            422: "invalid", 429: "too_many_attempts"}.get(status, "error")
    return JSONResponse({"ok": False, "error": {"code": code, "message": message}}, status)


@app.exception_handler(StarletteHTTPException)
async def on_http_error(_: Request, error: HTTPException):
    return problem(error.status_code, str(error.detail))


@app.exception_handler(RequestValidationError)
@app.exception_handler(ValidationError)
async def on_invalid(_: Request, error):
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"] if part not in ("body", "query"))
    return problem(422, f"{where}: {first['msg']}" if where else first["msg"])


# ---------- /mcp goes to the MCP server ----------
class McpRoute:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            await mcp_app({**scope, "path": "/mcp"}, receive, send)
        else:
            await self.inner(scope, receive, send)


mcp_server.TRANSPORT = httpx.ASGITransport(app=app)
app.add_middleware(McpRoute)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["Content-Disposition"])

dist = ROOT_DIR / "frontend" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True), name="admin-panel")
