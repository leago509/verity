import io

from .conftest import register


def audio(name="a.mp3", data=b"fake-audio"):
    return {"file": (name, io.BytesIO(data), "audio/mpeg")}


# ---------- auth ----------

def test_register_returns_token_and_user(client):
    data = register(client, name="Abdullah")
    assert data["token"] and data["token"] == data["access_token"]
    assert data["user"]["name"] == "Abdullah"
    assert data["user"]["user_id"] == str(data["user"]["id"])


def test_register_without_name_falls_back_to_email_prefix(client):
    res = client.post("/auth/register", json={"email": "sara@example.com", "password": "password123"})
    assert res.json()["user"]["name"] == "sara"


def test_duplicate_email_is_409(client):
    register(client)
    res = client.post("/auth/register", json={"email": "a@example.com", "password": "password123"})
    assert res.status_code == 409


def test_login_ok_and_bad_password(client):
    register(client)
    ok = client.post("/auth/login", json={"email": "a@example.com", "password": "password123"})
    assert ok.status_code == 200 and ok.json()["token"]
    bad = client.post("/auth/login", json={"email": "a@example.com", "password": "nope-nope"})
    assert bad.status_code == 401


def test_account_locks_after_five_failures(client):
    register(client)
    for _ in range(4):
        assert client.post("/auth/login", json={"email": "a@example.com", "password": "wrong-pass"}).status_code == 401
    fifth = client.post("/auth/login", json={"email": "a@example.com", "password": "wrong-pass"})
    assert fifth.status_code == 423
    # even the right password is refused while locked
    locked = client.post("/auth/login", json={"email": "a@example.com", "password": "password123"})
    assert locked.status_code == 423


def test_logout_and_me(client, auth):
    assert client.get("/auth/me", headers=auth).json()["email"] == "a@example.com"
    assert client.post("/auth/logout", headers=auth).status_code == 204
    assert client.post("/auth/logout").status_code == 401


# ---------- upload ----------

def test_single_part_upload_queues_immediately(client, auth, queued):
    res = client.post("/upload", headers=auth, files=audio(),
                      data={"title": "Sprint", "segment_index": 0, "segment_total": 1})
    assert res.status_code == 202
    body = res.json()
    assert body["meeting_id"] == body["job_id"]
    assert queued == [int(body["meeting_id"])]


def test_multi_part_upload_queues_only_after_last_part(client, auth, queued):
    first = client.post("/upload", headers=auth, files=audio("p1.mp3"),
                        data={"title": "Long meeting", "segment_index": 0, "segment_total": 2}).json()
    assert queued == []
    listing = client.get("/meetings", headers=auth).json()
    assert listing[0]["status"] == "PENDING"

    second = client.post("/upload", headers=auth, files=audio("p2.mp3"),
                         data={"title": "Long meeting", "segment_index": 1, "segment_total": 2,
                               "meeting_id": first["meeting_id"]})
    assert second.status_code == 202 and second.json()["meeting_id"] == first["meeting_id"]
    assert queued == [int(first["meeting_id"])]


def test_later_part_needs_meeting_id_and_rejects_duplicates(client, auth):
    no_id = client.post("/upload", headers=auth, files=audio(),
                        data={"title": "x", "segment_index": 1, "segment_total": 2})
    assert no_id.status_code == 400
    first = client.post("/upload", headers=auth, files=audio(),
                        data={"title": "x", "segment_index": 0, "segment_total": 2}).json()
    dup = client.post("/upload", headers=auth, files=audio(),
                      data={"title": "x", "segment_index": 0, "segment_total": 2,
                            "meeting_id": first["meeting_id"]})
    assert dup.status_code == 409


def test_upload_rejects_bad_type_and_empty_file(client, auth):
    bad = client.post("/upload", headers=auth, files=audio("notes.txt"), data={"title": "x"})
    assert bad.status_code == 415
    empty = client.post("/upload", headers=auth, files=audio("a.mp3", b""), data={"title": "x"})
    assert empty.status_code == 400


def test_upload_requires_login(client):
    assert client.post("/upload", files=audio(), data={"title": "x"}).status_code == 401


# ---------- meetings ----------

def test_list_and_detail_match_frontend_shape(client, auth):
    mid = client.post("/upload", headers=auth, files=audio(), data={"title": "Planning"}).json()["meeting_id"]
    item = client.get("/meetings", headers=auth).json()[0]
    assert item["meeting_id"] == mid
    assert item["source"] == "UPLOAD" and item["status"] == "PENDING"
    assert item["title"] == "Planning" and item["meeting_date"]

    detail = client.get(f"/meetings/{mid}", headers=auth).json()
    assert detail["minutes"] is None
    assert detail["claims"] == [] and detail["transcript"] == [] and detail["action_items"] == []


def test_other_users_meeting_is_404(client, auth):
    mid = client.post("/upload", headers=auth, files=audio(), data={"title": "Private"}).json()["meeting_id"]
    other = register(client, email="b@example.com")
    headers = {"Authorization": f"Bearer {other['token']}"}
    assert client.get(f"/meetings/{mid}", headers=headers).status_code == 404
    assert client.get("/meetings", headers=headers).json() == []


def test_detail_includes_transcript_claims_and_download(client, auth):
    from app.db import SessionLocal
    from app.models import Evidence, Meeting, Statement, TranscriptSegment

    mid = int(client.post("/upload", headers=auth, files=audio(), data={"title": "T"}).json()["meeting_id"])
    db = SessionLocal()
    m = db.get(Meeting, mid)
    m.status = "done"
    seg = TranscriptSegment(meeting_id=mid, idx=0, start_s=65, end_s=70, speaker="Speaker 2", text="We ship March 28.")
    db.add(seg)
    db.flush()
    claim = Statement(meeting_id=mid, kind="decision", text="Launch March 28", verdict="supported", confidence=0.9)
    claim.evidence.append(Evidence(segment_id=seg.id, retrieval_score=0.8))
    task = Statement(meeting_id=mid, kind="action_item", text="Send plan", assignee="Sara", due="Friday")
    task.evidence.append(Evidence(segment_id=seg.id))
    db.add_all([claim, task])
    db.commit()
    db.close()

    detail = client.get(f"/meetings/{mid}", headers=auth).json()
    assert detail["status"] == "COMPLETE"
    assert detail["transcript"][0]["speaker"] == "Speaker 2"
    assert detail["minutes"]["decisions"] == ["Launch March 28"]
    assert detail["claims"][0]["classification"] == "SUPPORTED"
    assert detail["claims"][0]["evidence"][0]["segment_id"] == str(seg.id)
    assert detail["action_items"][0]["owner"] == "Sara"
    assert detail["action_items"][0]["timestamp_ref"] == 65

    text = client.get(f"/meetings/{mid}/transcript/download", headers=auth)
    assert text.status_code == 200 and "[01:05] Speaker 2: We ship March 28." in text.text
    assert client.get(f"/meetings/{mid}/pdf", headers=auth).status_code == 501


# ---------- websocket ----------

def test_websocket_streams_status_and_closes_on_complete(client, auth):
    from app.db import SessionLocal
    from app.models import Meeting

    mid = int(client.post("/upload", headers=auth, files=audio(), data={"title": "W"}).json()["meeting_id"])
    token = auth["Authorization"].split()[1]
    with client.websocket_connect(f"/ws/meetings/{mid}") as ws:
        ws.send_json({"type": "auth", "token": token})
        assert ws.receive_json()["status"] == "PENDING"
        db = SessionLocal()
        db.get(Meeting, mid).status = "done"
        db.commit()
        db.close()
        assert ws.receive_json()["status"] == "COMPLETE"


def test_websocket_rejects_missing_or_wrong_auth(client, auth):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    mid = client.post("/upload", headers=auth, files=audio(), data={"title": "W"}).json()["meeting_id"]
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/meetings/{mid}") as ws:
            ws.send_json({"type": "auth", "token": "garbage"})
            ws.receive_json()
    assert exc.value.code == 4401
