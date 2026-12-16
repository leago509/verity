"""Live recording from the browser: start, send pieces, finish or cancel."""

from pathlib import Path

from app import recordings
from app.db import SessionLocal
from app.models import Meeting

from .conftest import register


def start(client, auth, title="Weekly sync"):
    res = client.post("/recordings", headers=auth, json={"title": title})
    assert res.status_code == 201, res.text
    return res.json()["meeting_id"]


def put(client, auth, mid, i, data: bytes):
    return client.put(f"/recordings/{mid}/chunks/{i}", headers=auth, content=data)


def test_pieces_are_joined_in_order_and_processing_is_queued(client, auth, queued):
    mid = start(client, auth)
    assert client.get(f"/meetings/{mid}", headers=auth).json()["status"] == "WAITING_RECORDING"
    # out of order, and piece 1 retried: the last copy wins
    assert put(client, auth, mid, 2, b"CCC").status_code == 204
    assert put(client, auth, mid, 0, b"AAA").status_code == 204
    assert put(client, auth, mid, 1, b"xxx").status_code == 204
    assert put(client, auth, mid, 1, b"BBB").status_code == 204
    res = client.post(f"/recordings/{mid}/finish", headers=auth)
    assert res.status_code == 202, res.text
    assert queued == [int(mid)]
    db = SessionLocal()
    m = db.get(Meeting, int(mid))
    assert m.status == "uploaded" and m.title == "Weekly sync"
    assert Path(m.parts[0].file_path).read_bytes() == b"AAABBBCCC"
    assert not any(Path(m.file_path).parent.glob("live-*"))  # piece folder removed
    db.close()
    assert client.get(f"/meetings/{mid}", headers=auth).json()["status"] == "PENDING"


def test_finish_refuses_gaps_and_empty_recordings(client, auth, queued):
    mid = start(client, auth)
    assert client.post(f"/recordings/{mid}/finish", headers=auth).status_code == 400
    put(client, auth, mid, 0, b"a")
    put(client, auth, mid, 2, b"c")
    res = client.post(f"/recordings/{mid}/finish", headers=auth)
    assert res.status_code == 409 and "1" in res.json()["detail"]
    put(client, auth, mid, 1, b"b")
    assert client.post(f"/recordings/{mid}/finish", headers=auth).status_code == 202
    # finished: no more pieces, no second finish
    assert put(client, auth, mid, 3, b"d").status_code == 409
    assert client.post(f"/recordings/{mid}/finish", headers=auth).status_code == 409
    assert queued == [int(mid)]


def test_limits(client, auth, monkeypatch):
    mid = start(client, auth)
    assert put(client, auth, mid, 0, b"").status_code == 400
    assert put(client, auth, mid, -1, b"a").status_code in (400, 404, 405, 422)
    monkeypatch.setattr(recordings, "MAX_CHUNK_MB", 0)
    assert put(client, auth, mid, 0, b"a").status_code == 413
    monkeypatch.setattr(recordings, "MAX_CHUNK_MB", 25)
    monkeypatch.setattr(recordings, "MAX_UPLOAD_MB", 0)
    assert put(client, auth, mid, 0, b"a").status_code == 413


def test_cancel_deletes_everything(client, auth):
    mid = start(client, auth)
    put(client, auth, mid, 0, b"a")
    db = SessionLocal()
    folder = Path(db.get(Meeting, int(mid)).file_path)
    db.close()
    assert folder.exists()
    assert client.delete(f"/recordings/{mid}", headers=auth).status_code == 204
    assert not folder.exists()
    assert client.get(f"/meetings/{mid}", headers=auth).status_code == 404


def test_other_users_cannot_touch_a_recording(client, auth):
    mid = start(client, auth)
    other = {"Authorization": f"Bearer {register(client, email='b@example.com')['token']}"}
    assert put(client, other, mid, 0, b"a").status_code == 404
    assert client.post(f"/recordings/{mid}/finish", headers=other).status_code == 404
    assert client.delete(f"/recordings/{mid}", headers=other).status_code == 404
    assert client.post("/recordings", json={}).status_code == 401


def test_default_title(client, auth):
    mid = start(client, auth, title="  ")
    assert client.get(f"/meetings/{mid}", headers=auth).json()["title"].startswith("Live recording ")


def test_a_browser_style_webm_survives_being_sent_in_pieces(client, auth, tmp_path):
    """MediaRecorder sends one continuous WebM/Opus stream cut into pieces. Joined again, the
    audio stage must read it like any upload."""
    import shutil
    import subprocess

    import pytest

    from app.pipeline import audio

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    src = tmp_path / "rec.webm"
    made = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-c:a", "libopus", str(src)], capture_output=True)
    if made.returncode != 0:
        pytest.skip("ffmpeg has no Opus encoder")
    data = src.read_bytes()
    mid = start(client, auth)
    third = len(data) // 3
    for i, piece in enumerate([data[:third], data[third:2 * third], data[2 * third:]]):
        assert put(client, auth, mid, i, piece).status_code == 204
    assert client.post(f"/recordings/{mid}/finish", headers=auth).status_code == 202
    db = SessionLocal()
    joined = Path(db.get(Meeting, int(mid)).parts[0].file_path)
    db.close()
    seconds = audio.prepare_audio([joined], tmp_path / "out.wav")
    assert 2.5 < seconds < 3.5
