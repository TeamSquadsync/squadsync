import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    """A fresh, seeded database per test, in demo (key-free) assistant mode."""
    from fastapi.testclient import TestClient

    from app.main import app
    settings.db_path = str(tmp_path / "test.db")
    # Tests use a throwaway SQLite file by default. To run the same tests against MySQL, point
    # SQUADSYNC_TEST_DATABASE_URL at an EMPTY test database: every table in it is dropped before each test.
    settings.database_url = os.environ.get("SQUADSYNC_TEST_DATABASE_URL", "")
    if settings.database_url:
        from app import db_mysql
        db_mysql.drop_everything()
    settings.demo_enabled = True
    settings.gemini_api_key = ""
    settings.groq_api_key = ""               # tests run the key-free demo assistant unless they say otherwise
    settings.firebase_credentials = ""       # tests never talk to the real Firebase, whatever .env says
    with TestClient(app) as c:
        yield c


def login(client, name: str) -> dict:
    r = client.post("/api/auth/login", json={"email": f"{name}@squadsync.demo", "password": "demo1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def finpulse(client, headers) -> dict:
    return next(p for p in client.get("/api/projects", headers=headers).json() if p["name"] == "FinPulse")
