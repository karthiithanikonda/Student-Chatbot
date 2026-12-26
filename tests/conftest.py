import os
import sys
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

# Tests never touch the real database. Set TEST_DATABASE_URL to run them on an empty PostgreSQL database.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="studbot-test-")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "")
for name in ("AI_PROVIDER", "AI_API_KEY", "AI_MODEL", "AI_BASE_URL", "SECRET_KEY"):
    os.environ[name] = ""

import fake_ai  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import ai, security  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

PASSWORD = "correct-horse-1"


@pytest.fixture(scope="session")
def ai_url():
    server = fake_ai.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


@pytest.fixture(autouse=True)
def clean():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    security.login_limiter.hits.clear()
    security.signup_limiter.hits.clear()
    fake_ai.requests.clear()
    fake_ai.behaviour.update(broken_json=0, busy=(), silent=())
    ai._busy_until.clear()


def sign_up(name: str) -> TestClient:
    client = TestClient(app)
    response = client.post("/api/signup", json={"name": name, "email": f"{name}@example.com", "password": PASSWORD})
    assert response.status_code == 201, response.text
    return client


@pytest.fixture
def admin(clean):
    return sign_up("Asha")


@pytest.fixture
def student(admin):
    return sign_up("Ravi")


@pytest.fixture
def with_ai(admin, ai_url):
    response = admin.put(
        "/api/admin/ai", json={"provider": "custom", "model": "fake-1", "base_url": ai_url, "api_key": "k-secret"}
    )
    assert response.status_code == 200, response.text
    fake_ai.requests.clear()
