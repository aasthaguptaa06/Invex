import os
import tempfile

# A throwaway database, set before the app is imported.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ["LLM_API_KEY"] = ""
os.environ["JWT_SECRET"] = "test-secret-that-is-long-enough-for-hs256"
for name in ("DEMO_PASSWORD", "DEMO_AGENT_VIEWER_KEY", "DEMO_AGENT_OPERATOR_KEY", "SEED_ON_START"):
    os.environ.pop(name, None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import migrate, seed  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh_data(client):
    migrate(reset=True)
    seed()


def _login(client, email):
    reply = client.post("/api/auth/login", json={"email": email, "password": "invex123"})
    return {"Authorization": f"Bearer {reply.json()['token']}"}


@pytest.fixture
def admin(client):
    return _login(client, "admin@invex.demo")


@pytest.fixture
def manager(client):
    return _login(client, "manager@invex.demo")


@pytest.fixture
def analyst(client):
    return _login(client, "analyst@invex.demo")


@pytest.fixture
def agent(client):
    def login(key):
        reply = client.post("/agent/v1/auth/token", json={"api_key": key})
        return {"Authorization": f"Bearer {reply.json()['data']['access_token']}"}
    return login
