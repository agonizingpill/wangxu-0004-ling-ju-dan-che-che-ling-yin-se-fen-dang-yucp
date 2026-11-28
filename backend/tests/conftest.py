import os
import sys

import pytest

BACKEND = "/workspace/backend"
sys.path.insert(0, BACKEND)
os.environ.setdefault(
    "DATABASE_URL", "postgresql://wangxu@/wangxu?host=/tmp/pgrun&port=5439"
)
os.environ.setdefault("PROJECT_ID", "wangxu-test")
os.environ.setdefault("JWT_SECRET", "0123456789abcdef0123456789abcdef")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ["SEED_DEMO"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from core.bootstrap import migrate  # noqa: E402
from core.db import transaction  # noqa: E402
from core.passwords import encode_password  # noqa: E402
from main import app  # noqa: E402

WIPE = (
    "TRUNCATE audit_events, jobs, tone_grades, tone_runs, kit_bells, teaching_kits, "
    "band_switch_blockers, band_switch_votes, band_switch_proposals, active_grading, "
    "bell_readings, bells, bell_batches, users RESTART IDENTITY CASCADE"
)


@pytest.fixture(scope="session")
def client():
    migrate()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def clean_db():
    with transaction() as conn:
        conn.execute(WIPE)
        for role in ("admin", "operator", "viewer"):
            conn.execute(
                "INSERT INTO users(username,password,role) VALUES (%s,%s,%s)",
                (role, encode_password(f"{role}-pw"), role),
            )
    yield


@pytest.fixture()
def auth(client):
    def login(username):
        resp = client.post(
            "/auth/login", json={"username": username, "password": f"{username}-pw"}
        )
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return login
