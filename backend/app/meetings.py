import asyncio
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import get_current_user
from .db import SessionLocal, get_db
from .models import Meeting, MeetingPart, User
from .security import decode_access_token
from .tasks import process_meeting

UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", "/data/uploads"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "500"))
ALLOWED_EXTENSIONS = {
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac",
    ".mp4", ".mkv", ".mov", ".webm",
}
CHUNK = 1024 * 1024  # read uploads 1 MB at a time

router = APIRouter(prefix="/meetings", tags=["meetings"])
upload_router = APIRouter(tags=["upload"])
ws_router = APIRouter(tags=["progress"])

# ---------------------------------------------------------------------------
# What the frontend sees. Internally Meeting.status uses the pipeline names from
# models.py; the API reports the frontend's state machine (WAITING_RECORDING ...).
# ---------------------------------------------------------------------------

STATUS_TO_API = {
    "uploading": "PENDING",  # waiting for the remaining parts of a multi-part upload
    "uploaded": "PENDING",
    "downloading": "DOWNLOADING",
    "processing": "TRANSCRIBING",
    "transcribing": "TRANSCRIBING",
    "diarizing": "TRANSCRIBING",
    "indexing": "GENERATING",
    "summarising": "GENERATING",
    "verifying": "VERIFYING",
    "done": "COMPLETE",
    "failed": "FAILED",
}
SOURCE_TO_API = {"upload": "UPLOAD", "google_meet": "GOOGLE_MEET"}
VERDICT_TO_API = {
    "supported": ("SUPPORTED", "ENTAILMENT"),
    "partially_supported": ("PARTIALLY_SUPPORTED", "NEUTRAL"),
    "unsupported": ("UNSUPPORTED", "CONTRADICTION"),
}
FINISHED = ("COMPLETE", "FAILED")
# Shown when a line has no speaker. Never "Speaker 1": that is a real, detected voice.
UNKNOWN_SPEAKER = "Unknown speaker"


def api_status(internal: str) -> str:
    return STATUS_TO_API.get(internal, "PENDING")


class MeetingOut(BaseModel):
    """Shape of the original POST /meetings endpoint (kept for compatibility)."""

    id: int
    title: str
    original_filename: str | None
    status: str
    error: str | None
    source: str
    meeting_date: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class MeetingSummaryOut(BaseModel):
    meeting_id: str
    title: str
    meeting_date: datetime
    source: str  # UPLOAD | GOOGLE_MEET
    status: str  # WAITING_RECORDING | DOWNLOADING | PENDING | TRANSCRIBING | GENERATING | VERIFYING | COMPLETE | FAILED
    failure_reason: str | None = None
    results_ready_notice: bool = False


class TranscriptSegmentOut(BaseModel):
    segment_id: str
    speaker: str
    start: float
    end: float
    text: str


class DiscussionPointOut(BaseModel):
    topic: str
    summary: str


class MinutesOut(BaseModel):
    executive_summary: str
    discussion_points: list[DiscussionPointOut]
    decisions: list[str]
    open_questions: list[str]


class ActionItemOut(BaseModel):
    item_id: str
    owner: str | None
    task: str
    deadline: str | None
    priority: str | None
    timestamp_ref: float


class EvidenceOut(BaseModel):
    segment_id: str
    similarity_score: float


class ClaimOut(BaseModel):
    result_id: str
    statement_text: str
    classification: str
    ragas_score: float
    nli_label: str
    evidence: list[EvidenceOut]


class MeetingDetailOut(MeetingSummaryOut):
    media_url: str | None = None
    minutes: MinutesOut | None = None
    action_items: list[ActionItemOut] = []
    claims: list[ClaimOut] = []
    transcript: list[TranscriptSegmentOut] = []
    mentioned_names: list[str] = []
    speaker_notice: str | None = None  # why speakers are not labelled, if they are not
    stage_seconds: dict[str, float] = {}  # how long each processing stage took (NFR-01)


def get_own_meeting(db: Session, user: User, meeting_id: int) -> Meeting:
    meeting = db.get(Meeting, meeting_id)
    # 404 (not 403) for other people's meetings, so ids can't be probed
    if meeting is None or meeting.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return meeting


def to_summary(m: Meeting) -> MeetingSummaryOut:
    st = api_status(m.status)
    return MeetingSummaryOut(
        meeting_id=str(m.id),
        title=m.title,
        meeting_date=m.meeting_date or m.created_at,
        source=SOURCE_TO_API.get(m.source, "UPLOAD"),
        status=st,
        failure_reason=m.error if st == "FAILED" else None,
        results_ready_notice=st == "COMPLETE",
    )


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def to_detail(m: Meeting) -> MeetingDetailOut:
    segments = [
        TranscriptSegmentOut(
            segment_id=str(s.id),
            speaker=s.speaker or UNKNOWN_SPEAKER,
            start=s.start_s,
            end=s.end_s,
            text=s.text,
        )
        for s in m.segments
    ]
    kinds = ("summary", "discussion_point", "decision", "open_question", "action_item")
    by_kind: dict[str, list] = {k: [] for k in kinds}
    for st in m.statements:  # already in minutes order (Statement.position)
        by_kind.setdefault(st.kind, []).append(st)

    minutes = None
    if any(by_kind[k] for k in kinds):
        minutes = MinutesOut(
            executive_summary=" ".join(_sentence(s.text) for s in by_kind["summary"]),
            discussion_points=[
                DiscussionPointOut(topic=s.topic or "Discussion", summary=s.text)
                for s in by_kind["discussion_point"]
            ],
            decisions=[s.text for s in by_kind["decision"]],
            open_questions=[s.text for s in by_kind["open_question"]],
        )

    def first_evidence_time(st) -> float:
        times = [e.segment.start_s for e in st.evidence if e.segment is not None]
        return min(times) if times else 0.0

    action_items = [
        ActionItemOut(
            item_id=str(st.id),
            owner=st.assignee,
            task=st.text,
            deadline=st.due,
            priority=st.priority if st.priority in ("HIGH", "MEDIUM", "LOW") else None,
            timestamp_ref=first_evidence_time(st),
        )
        for st in by_kind["action_item"]
    ]

    claims = []
    for st in m.statements:
        if st.verdict not in VERDICT_TO_API:
            continue  # not verified yet
        classification, nli = VERDICT_TO_API[st.verdict]
        claims.append(
            ClaimOut(
                result_id=str(st.id),
                statement_text=st.text,
                classification=classification,
                # Support score: the best NLI entailment probability for this claim (0..1).
                # The field keeps the contract's name; Ragas is not run in the pipeline yet.
                ragas_score=st.confidence or 0.0,
                nli_label=st.nli_label or nli,  # rows from before migration 0005 have no label
                evidence=[
                    EvidenceOut(segment_id=str(e.segment_id), similarity_score=e.retrieval_score or 0.0)
                    for e in st.evidence
                ],
            )
        )

    return MeetingDetailOut(
        **to_summary(m).model_dump(),
        media_url=None,  # a media endpoint for the player comes later
        minutes=minutes,
        action_items=action_items,
        claims=claims,
        transcript=segments,
        mentioned_names=m.mentioned_names or [],
        speaker_notice=m.speaker_notice,
        stage_seconds=m.stage_seconds or {},
    )


def save_upload(file: UploadFile, user: User) -> tuple[Path, str]:
    """Validates the file type, streams it to disk and returns (path, original filename)."""
    original = os.path.basename(file.filename or "")
    suffix = Path(original).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type '{suffix}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    user_dir = UPLOAD_DIR / str(user.id)
    user_dir.mkdir(parents=True, exist_ok=True)
    dest = user_dir / f"{uuid.uuid4().hex}{suffix}"

    limit = MAX_UPLOAD_MB * 1024 * 1024
    written = 0
    try:
        with open(dest, "wb") as out:
            while chunk := file.file.read(CHUNK):
                written += len(chunk)
                if written > limit:
                    raise HTTPException(
                        status_code=413, detail=f"File too large (max {MAX_UPLOAD_MB} MB)"
                    )
                out.write(chunk)
        if written == 0:
            raise HTTPException(status_code=400, detail="File is empty")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return dest, original


def queue_processing(db: Session, meeting: Meeting) -> None:
    try:
        process_meeting.delay(meeting.id)
    except Exception as exc:  # Redis unreachable, etc.
        meeting.status = "failed"
        meeting.error = f"Could not queue job: {exc}"[:1000]
        db.commit()
        raise HTTPException(status_code=503, detail="Could not queue processing job")


# ---------------------------------------------------------------------------
# /meetings
# ---------------------------------------------------------------------------


@router.get("", response_model=list[MeetingSummaryOut])
def list_meetings(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The logged-in user's meetings, newest first."""
    meetings = db.scalars(
        select(Meeting)
        .where(Meeting.owner_id == user.id)
        .order_by(Meeting.created_at.desc(), Meeting.id.desc())
    ).all()
    return [to_summary(m) for m in meetings]


@router.post("", response_model=MeetingOut, status_code=status.HTTP_202_ACCEPTED)
def upload_meeting(
    file: UploadFile = File(...),
    title: str | None = Form(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Single-file upload. (The web app uses POST /upload, which also supports several parts.)"""
    dest, original = save_upload(file, user)
    meeting = Meeting(
        owner_id=user.id,
        title=(title or "").strip() or Path(original).stem or "Untitled meeting",
        original_filename=original,
        file_path=str(dest),
        status="uploaded",
        meeting_date=datetime.now(timezone.utc),
    )
    meeting.parts.append(MeetingPart(idx=0, file_path=str(dest), original_filename=original))
    db.add(meeting)
    db.commit()
    queue_processing(db, meeting)
    return meeting


@router.get("/{meeting_id}", response_model=MeetingDetailOut)
def get_meeting(
    meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return to_detail(get_own_meeting(db, user, meeting_id))


@router.get("/{meeting_id}/transcript/download", response_class=PlainTextResponse)
def download_transcript(
    meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    meeting = get_own_meeting(db, user, meeting_id)
    lines = []
    for s in meeting.segments:
        minutes, seconds = divmod(int(s.start_s), 60)
        lines.append(f"[{minutes:02d}:{seconds:02d}] {s.speaker or UNKNOWN_SPEAKER}: {s.text}")
    return PlainTextResponse(
        "\n".join(lines) + "\n",
        headers={"Content-Disposition": f'attachment; filename="transcript-{meeting.id}.txt"'},
    )


@router.get("/{meeting_id}/pdf")
def download_pdf(
    meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    get_own_meeting(db, user, meeting_id)  # 404 for strangers first
    raise HTTPException(status_code=501, detail="PDF export is not implemented yet.")


# ---------------------------------------------------------------------------
# POST /upload: the web app's upload. One request per recording part.
# ---------------------------------------------------------------------------


@upload_router.post("/upload", status_code=status.HTTP_202_ACCEPTED)
def upload_part(
    file: UploadFile = File(...),
    title: str = Form(...),
    segment_index: int = Form(0),
    segment_total: int = Form(1),
    meeting_id: int | None = Form(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Uploads one part of a meeting. Part 0 creates the meeting; later parts send its
    meeting_id. Processing is queued once all `segment_total` parts have arrived."""
    if segment_total < 1 or not 0 <= segment_index < segment_total:
        raise HTTPException(status_code=400, detail="Invalid segment_index / segment_total")

    meeting: Meeting | None = None
    if segment_index > 0 and meeting_id is None:
        raise HTTPException(status_code=400, detail="meeting_id is required for later parts")
    if meeting_id is not None:  # joining an existing meeting
        meeting = get_own_meeting(db, user, meeting_id)
        if meeting.status != "uploading":
            raise HTTPException(status_code=409, detail="This meeting is no longer accepting parts")
        if any(p.idx == segment_index for p in meeting.parts):
            raise HTTPException(status_code=409, detail=f"Part {segment_index} was already uploaded")

    dest, original = save_upload(file, user)

    if meeting is None:
        meeting = Meeting(
            owner_id=user.id,
            title=title.strip() or Path(original).stem or "Untitled meeting",
            original_filename=original,
            file_path=str(dest),  # the first part; the pipeline should use meeting.parts
            status="uploading",
            meeting_date=datetime.now(timezone.utc),
        )
        db.add(meeting)

    meeting.parts.append(MeetingPart(idx=segment_index, file_path=str(dest), original_filename=original))
    db.commit()

    received = db.scalar(select(func.count()).select_from(MeetingPart).where(MeetingPart.meeting_id == meeting.id))
    if received >= segment_total:
        meeting.status = "uploaded"
        db.commit()
        queue_processing(db, meeting)

    return {"job_id": str(meeting.id), "meeting_id": str(meeting.id)}


# ---------------------------------------------------------------------------
# WSS /ws/meetings/{id}: live progress. The first message must be {"type":"auth","token":...}
# ---------------------------------------------------------------------------

POLL_SECONDS = float(os.environ.get("WS_POLL_SECONDS", "1.5"))


def _progress_for(meeting_id: int, user_id: int) -> dict | None:
    db = SessionLocal()
    try:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None or meeting.owner_id != user_id:
            return None
        parts = db.scalar(select(func.count()).select_from(MeetingPart).where(MeetingPart.meeting_id == meeting_id))
        event = {"status": api_status(meeting.status), "segments_total": parts or 0}
        if event["status"] == "FAILED" and meeting.error:
            event["message"] = meeting.error
        return event
    finally:
        db.close()


@ws_router.websocket("/ws/meetings/{meeting_id}")
async def meeting_progress(ws: WebSocket, meeting_id: int):
    await ws.accept()
    user_id = None
    try:
        first = await asyncio.wait_for(ws.receive_json(), timeout=10)
        if first.get("type") == "auth":
            user_id = decode_access_token(str(first.get("token") or ""))
    except Exception:
        user_id = None
    if user_id is None:
        await ws.close(code=4401)  # not authenticated
        return

    last = None
    try:
        while True:
            event = await run_in_threadpool(_progress_for, meeting_id, user_id)
            if event is None:
                await ws.close(code=4404)  # not found / not yours
                return
            if event != last:
                await ws.send_json(event)
                last = event
            if event["status"] in FINISHED:
                await ws.close()
                return
            await asyncio.sleep(POLL_SECONDS)
    except Exception:
        # client went away mid-stream
        return
