import os
import tempfile
import uuid

_tmp = tempfile.mkdtemp()
os.environ.update(DATABASE_URL=f"sqlite:///{_tmp}/test.db", SEED_DEMO="false", JWT_SECRET="test-secret-test-secret-test-secret",
                  PUBLIC_RATE_PER_MIN="1000", FETCH_WEBSITES="false", TRIAGE_BACKEND="rules", LLM_API_KEY="", FX_SOURCE_URL="")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_router(monkeypatch):
    from app import llm
    llm.cache.data.clear()
    llm.cache.hits = llm.cache.misses = 0
    llm.router.state.clear()
    monkeypatch.setattr(llm.router, "probe", lambda m, need: True)


@pytest.fixture(scope="session", autouse=True)
def tables():
    from app.db import init_db
    init_db()


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth_for(client):
    """Register a fresh workspace; returns (auth headers, workspace id)."""
    def make():
        from app.auth import workspace_from
        r = client.post("/api/auth/register", json={"name": "Owner", "email": f"{uuid.uuid4().hex[:10]}@example.com", "password": "password123"})
        tok = r.json()["token"]
        return {"Authorization": f"Bearer {tok}"}, workspace_from(f"Bearer {tok}")
    return make


@pytest.fixture
def demo_auth(client):
    r = client.post("/api/auth/login", json={"email": "demo@agentdesk.app", "password": "demo1234"})
    return {"Authorization": f"Bearer {r.json()['token']}"}
