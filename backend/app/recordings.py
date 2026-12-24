"""Live recording from the browser, for meetings that cannot be recorded in the cloud.

The meeting page in the browser captures the meeting's audio while it happens and sends it
here in short pieces (MediaRecorder chunks), so a closed tab or a dropped connection loses
at most the last few seconds:

    POST   /recordings                        -> 201 {meeting_id}      start
    PUT    /recordings/{id}/chunks/{index}    raw bytes -> 204         one piece, 0, 1, 2 ...
    POST   /recordings/{id}/finish            -> 202 {job_id, meeting_id}
    DELETE /recordings/{id}                   -> 204                   cancel and delete

The pieces are parts of one continuous WebM stream (only the first carries the header), so
finishing simply joins them in order and hands the file to the normal pipeline. Sending the
same index twice replaces it, so the browser can safely retry a piece that failed.
"""

import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .auth import get_current_user
from .db import get_db
from .meetings import MAX_UPLOAD_MB, UPLOAD_DIR, get_own_meeting, queue_processing
from .models import Meeting, MeetingPart, User

MAX_CHUNK_MB = int(os.environ.get("MAX_CHUNK_MB", "25"))
MAX_CHUNKS = 100_000  # about 35 days of 30-second pieces: a sanity limit, not a real one

router = APIRouter(prefix="/recordings", tags=["live recording"])


class StartIn(BaseModel):
    title: str | None = None


def _live_meeting(db: Session, user: User, meeting_id: int) -> Meeting:
    meeting = get_own_meeting(db, user, meeting_id)
    if meeting.status != "recording":
        raise HTTPException(status_code=409, detail="This recording has already finished")
    return meeting


def _chunk_dir(meeting: Meeting) -> Path:
    path = Path(meeting.file_path or "")
    # The folder is always one we created under UPLOAD_DIR; refuse anything else
    if not meeting.file_path or UPLOAD_DIR.resolve() not in path.resolve().parents:
        raise HTTPException(status_code=500, detail="Recording storage is missing")
    return path


def _chunks(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.part"))


@router.post("", status_code=status.HTTP_201_CREATED)
def start_recording(body: StartIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    meeting = Meeting(
        owner_id=user.id,
        title=(body.title or "").strip() or f"Live recording {now:%Y-%m-%d %H:%M}",
        original_filename="live-recording.webm",
        status="recording",
        meeting_date=now,
    )
    db.add(meeting)
    db.commit()
    folder = UPLOAD_DIR / str(user.id) / f"live-{meeting.id}-{uuid.uuid4().hex[:8]}"
    folder.mkdir(parents=True, exist_ok=True)
    meeting.file_path = str(folder)
    db.commit()
    return {"meeting_id": str(meeting.id)}


@router.put("/{meeting_id}/chunks/{index}", status_code=status.HTTP_204_NO_CONTENT)
async def put_chunk(
    meeting_id: int,
    index: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not 0 <= index < MAX_CHUNKS:
        raise HTTPException(status_code=400, detail="Invalid chunk index")
    meeting = _live_meeting(db, user, meeting_id)
    folder = _chunk_dir(meeting)

    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="Empty chunk")
    if len(data) > MAX_CHUNK_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Chunk too large (max {MAX_CHUNK_MB} MB)")
    target = folder / f"{index:06d}.part"
    stored = sum(p.stat().st_size for p in _chunks(folder) if p != target)
    if stored + len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Recording too large (max {MAX_UPLOAD_MB} MB)")

    tmp = folder / f"{index:06d}.tmp"
    tmp.write_bytes(data)
    tmp.replace(target)  # a half-written piece is never mistaken for a whole one


@router.post("/{meeting_id}/finish", status_code=status.HTTP_202_ACCEPTED)
def finish_recording(meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    meeting = _live_meeting(db, user, meeting_id)
    folder = _chunk_dir(meeting)
    chunks = _chunks(folder)
    if not chunks:
        raise HTTPException(status_code=400, detail="Nothing was recorded")
    have = {int(p.stem) for p in chunks}
    missing = sorted(set(range(max(have) + 1)) - have)
    if missing:
        shown = ", ".join(map(str, missing[:10]))
        raise HTTPException(status_code=409, detail=f"Pieces still missing: {shown}. Send them, then finish again.")

    dest = UPLOAD_DIR / str(user.id) / f"{uuid.uuid4().hex}.webm"
    with open(dest, "wb") as out:
        for p in chunks:
            with open(p, "rb") as src:
                shutil.copyfileobj(src, out)
    shutil.rmtree(folder, ignore_errors=True)

    meeting.file_path = str(dest)
    meeting.parts.append(MeetingPart(idx=0, file_path=str(dest), original_filename="live-recording.webm"))
    meeting.status = "uploaded"
    db.commit()
    queue_processing(db, meeting)
    return {"job_id": str(meeting.id), "meeting_id": str(meeting.id)}


@router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_recording(meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    meeting = _live_meeting(db, user, meeting_id)
    shutil.rmtree(_chunk_dir(meeting), ignore_errors=True)
    db.delete(meeting)
    db.commit()
