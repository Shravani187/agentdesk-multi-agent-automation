import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.update(DATABASE_URL=f"sqlite:///{_tmp}/test.db", SEED_DEMO="false", JWT_SECRET="test-secret-test-secret-test-secret",
                  PUBLIC_RATE_PER_MIN="1000", FETCH_WEBSITES="false", TRIAGE_BACKEND="rules", LLM_API_KEY="")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def tables():
    from app.db import init_db
    init_db()


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def auth(client):
    r = client.post("/api/auth/login", json={"email": "demo@agentdesk.app", "password": "demo1234"})
    return {"Authorization": f"Bearer {r.json()['token']}"}
