import os
import tempfile

# Must be set before the app is imported: it reads these at import time.
_tmp = tempfile.mkdtemp(prefix="verity-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["WS_POLL_SECONDS"] = "0.05"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import meetings  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    queued = []
    monkeypatch.setattr(meetings.process_meeting, "delay", lambda meeting_id: queued.append(meeting_id))
    return queued


@pytest.fixture
def queued(fresh_db):
    return fresh_db


@pytest.fixture
def client():
    return TestClient(app)


def register(client, email="a@example.com", name="Abdullah", password="password123"):
    res = client.post("/auth/register", json={"name": name, "email": email, "password": password})
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture
def auth(client):
    data = register(client)
    return {"Authorization": f"Bearer {data['token']}"}
