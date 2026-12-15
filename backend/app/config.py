"""All settings come from environment variables (see .env.example)."""
import os
import secrets
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent


def _load_env_file(path: Path) -> None:
    """Tiny .env loader. Real environment variables always win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(ROOT_DIR / ".env")


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or f"sqlite:///{BACKEND_DIR / 'invex.db'}"
    # Render and Neon hand out postgres:// URLs; SQLAlchemy needs the driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()
# Without a real JWT_SECRET a random one is used, so logins end whenever the server restarts.
JWT_SECRET = os.getenv("JWT_SECRET", "")
if not JWT_SECRET or JWT_SECRET.startswith("replace-with"):
    JWT_SECRET = secrets.token_hex(32)
USER_TOKEN_HOURS = 12
AGENT_TOKEN_MINUTES = 60

# Any OpenAI-compatible chat endpoint. Leave LLM_API_KEY empty to use the built-in parser only.
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.8-flash")

CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
SEED_ON_START = os.getenv("SEED_ON_START", "true").lower() == "true"

# Demo logins. Override them through the environment for anything beyond a demo.
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "invex123")
DEMO_AGENT_VIEWER_KEY = os.getenv("DEMO_AGENT_VIEWER_KEY", "invex_demo_viewer_key")
DEMO_AGENT_OPERATOR_KEY = os.getenv("DEMO_AGENT_OPERATOR_KEY", "invex_demo_operator_key")

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
