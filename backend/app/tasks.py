"""Background jobs. The worker runs these, not the API.

process_meeting runs the AI stages in order, updating Meeting.status as it goes:

    uploaded -> processing (prepare audio) -> transcribing -> ... -> done

    uploaded -> processing -> transcribing -> diarizing -> indexing -> summarising
             -> verifying -> done        (or failed, with a readable reason, at any point)

Stages 1-6 (audio, transcript, speakers) always run. Stages 7-9 (index, minutes, claim check)
run when OLLAMA_URL is set; without it the meeting finishes with the transcript only.
"""

import logging
import os
import shutil
import time
import uuid
from datetime import timedelta
from pathlib import Path

from celery.signals import worker_ready
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from . import google_api
from .celery_app import celery_app
from .db import SessionLocal
from .models import (
    Evidence,
    GoogleConnection,
    Meeting,
    RecordingIngestion,
    Statement,
    TranscriptSegment,
)
from .pipeline import PipelineError, audio, diarize, indexing, minutes, names, transcribe, verify

log = logging.getLogger(__name__)

# Scratch space for the converted audio. Deleted when each meeting finishes.
WORK_DIR = Path(os.environ.get("WORK_DIR", os.environ.get("UPLOAD_DIR", "/data/uploads") + "/work"))


# meeting id -> (stage now running, when it started). Used to time each stage.
_clock: dict[int, tuple[str, float]] = {}
TIMED_STAGES = {"processing", "transcribing", "diarizing", "indexing", "summarising", "verifying"}


def set_status(db, meeting: Meeting, status: str, error: str | None = None) -> None:
    """Moves the meeting to the next stage and records how long the previous one took in
    Meeting.stage_seconds, e.g. {"transcribing": 25.1, "diarizing": 61.0, ...}."""
    now = time.monotonic()
    if status == "processing":  # a new run starts from zero
        meeting.stage_seconds = {}
        _clock.pop(meeting.id, None)
    previous = _clock.pop(meeting.id, None)
    if previous is not None:
        stage, started = previous
        timings = dict(meeting.stage_seconds or {})
        timings[stage] = round(timings.get(stage, 0.0) + now - started, 1)
        meeting.stage_seconds = timings
    if status in TIMED_STAGES:
        _clock[meeting.id] = (status, now)
    meeting.status = status
    meeting.error = error
    db.commit()
    log.info("meeting %s -> %s", meeting.id, status)
    if status in ("done", "failed") and meeting.stage_seconds:
        total = sum(meeting.stage_seconds.values())
        parts = ", ".join(f"{k} {v:.0f}s" for k, v in meeting.stage_seconds.items())
        log.info("meeting %s took %.0fs: %s", meeting.id, total, parts)


def save_transcript(db, meeting_id: int, segments, speakers=None) -> None:
    """Replaces the meeting's transcript. Never appends: a retried job must not duplicate it."""
    db.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))
    speakers = speakers or [None] * len(segments)
    db.add_all(
        TranscriptSegment(meeting_id=meeting_id, idx=i, start_s=s.start, end_s=s.end, text=s.text, speaker=who)
        for i, (s, who) in enumerate(zip(segments, speakers))
    )


@celery_app.task(name="warm_up")
def warm_up() -> None:
    """Loads the models before the first meeting needs them. It runs as a normal job because
    models have to be loaded in the process that uses them. Never fails: a model that does
    not load here is tried again, and reported properly, when a meeting needs it."""
    wanted = [("transcription", transcribe.get_batched if transcribe.WHISPER_BATCH_SIZE > 0 else transcribe.get_model),
              ("names", names.get_nlp)]
    if diarize.enabled():
        wanted.append(("speakers", diarize.get_pipeline))
    if minutes.enabled():
        wanted += [("search", indexing.get_model), ("claim checking", verify.get_nli)]
    for what, load in wanted:
        try:
            load()
        except Exception as exc:
            log.warning("could not load the %s model early: %s", what, exc)


@worker_ready.connect
def queue_warm_up(**_) -> None:
    if os.environ.get("PRELOAD_MODELS", "1") != "0":
        warm_up.apply_async(expires=600)


@celery_app.task(name="process_meeting")
def process_meeting(meeting_id: int) -> None:
    db = SessionLocal()
    work = WORK_DIR / str(meeting_id)
    try:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            log.warning("meeting %s no longer exists, skipping", meeting_id)
            return

        # Stage 1: merge the uploaded part(s) into one clean WAV file
        set_status(db, meeting, "processing")
        part_files = [Path(p.file_path) for p in meeting.parts] or [Path(meeting.file_path)]
        wav = work / "audio.wav"
        duration = audio.prepare_audio(part_files, wav)
        log.info("meeting %s: %.0fs of audio", meeting_id, duration)

        # Stage 2: speech to text
        set_status(db, meeting, "transcribing")
        segments = transcribe.transcribe(wav)
        if not segments:
            raise PipelineError("No speech was detected in the recording")
        save_transcript(db, meeting_id, segments)
        meeting.mentioned_names = names.find_names([s.text for s in segments])
        log.info("meeting %s: %d possible names found", meeting_id, len(meeting.mentioned_names))
        db.commit()

        # Stage 3: who said what. Optional: if it is off or fails, the transcript is kept as is
        # and the meeting page says why there are no speakers. Lines are cut where the speaker
        # changes, so they are saved again. This must stay before the minutes, whose evidence
        # points at these rows.
        if diarize.enabled():
            set_status(db, meeting, "diarizing")
        result = diarize.label_speakers(wav, segments)
        meeting.speaker_notice = result.notice
        if any(result.speakers):
            save_transcript(db, meeting_id, result.segments, result.speakers)
        db.commit()

        # Stages 7-9: minutes and claim checking
        if minutes.enabled():
            write_minutes(db, meeting)
        else:
            log.info("OLLAMA_URL not set, finishing with the transcript only")

        set_status(db, meeting, "done")
    except PipelineError as exc:
        # A problem with the recording: tell the user why. Not a crash, so no re-raise.
        db.rollback()
        meeting = db.get(Meeting, meeting_id)
        if meeting is not None:
            set_status(db, meeting, "failed", error=str(exc)[:1000])
    except Exception as exc:
        db.rollback()
        meeting = db.get(Meeting, meeting_id)
        if meeting is not None:
            set_status(db, meeting, "failed", error=f"Processing failed: {exc}"[:1000])
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
        db.close()


# Open questions are shown in the minutes but not checked: a question is neither true nor false.
UNCHECKED_KINDS = {"open_question"}


def statements_from_minutes(meeting_id: int, m: minutes.Minutes) -> list[tuple[Statement, list[float]]]:
    """One row per statement, in the order the minutes show them, each with the transcript
    times the model cited for it."""
    rows: list[tuple[Statement, list[float]]] = []

    def add(times, **kw):
        rows.append((Statement(meeting_id=meeting_id, position=len(rows), **kw), times))

    for p in m.summary:
        add(p.times, kind="summary", text=p.text)
    for p in m.discussion_points:
        add(p.times, kind="discussion_point", topic=p.topic[:255], text=p.summary or p.topic)
    for d in m.decisions:
        add(d.times, kind="decision", text=d.text)
    for q in m.open_questions:
        add(q.times, kind="open_question", text=q.text)
    for a in m.action_items:
        add(
            a.times,
            kind="action_item",
            text=a.task,
            assignee=(a.owner or None) and a.owner[:255],
            due=(a.deadline or None) and a.deadline[:64],
            priority=a.priority,
        )
    return rows


def write_minutes(db, meeting: Meeting) -> None:
    rows = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.meeting_id == meeting.id)
        .order_by(TranscriptSegment.idx)
    ).all()
    segments = [indexing.SegmentRow(r.id, r.start_s, r.end_s, r.speaker, r.text) for r in rows]

    # Stage 7: chunk, embed, index
    set_status(db, meeting, "indexing")
    index = indexing.build_index(meeting.id, segments)

    # Stage 8: minutes and action items
    set_status(db, meeting, "summarising")
    result = minutes.generate_minutes(segments)
    # A rerun replaces the old minutes. Evidence first, for databases without cascades.
    old = select(Statement.id).where(Statement.meeting_id == meeting.id)
    db.execute(delete(Evidence).where(Evidence.statement_id.in_(old)))
    db.execute(delete(Statement).where(Statement.meeting_id == meeting.id))
    pairs = statements_from_minutes(meeting.id, result)
    if not pairs:
        raise PipelineError("The minutes model found nothing to report in this meeting")
    statements = [st for st, _ in pairs]
    db.add_all(statements)
    db.commit()

    # Stage 9: check every statement against the transcript
    set_status(db, meeting, "verifying")
    valid_ids = {s.id for s in segments}
    for st, times in pairs:
        if st.kind in UNCHECKED_KINDS or verify.is_overview(st.text):
            continue
        v = verify.verify_claim(st.text, index, times)
        st.verdict, st.nli_label, st.confidence = v.classification, v.nli_label, v.score
        st.evidence = [
            Evidence(segment_id=seg_id, retrieval_score=sim, entailment_score=ent)
            for seg_id, sim, ent in v.evidence
            if seg_id in valid_ids
        ]
    db.commit()
    counts: dict[str, int] = {}
    for st in statements:
        if st.verdict:
            counts[st.verdict] = counts.get(st.verdict, 0) + 1
    log.info("meeting %s: %d statements checked %s", meeting.id, len(statements), counts)


# ---------------------------------------------------------------------------
# Google Meet ingestion
#
# A recording can be reported twice (push event AND polling). RecordingIngestion.recording_name
# is unique, so it is only ever imported once. Polling is the safety net: if a push event is
# lost, or Pub/Sub is not set up at all, reconcile_google_meet still finds the recording.
# ---------------------------------------------------------------------------

UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", "/data/uploads"))
RECONCILE_LOOKBACK_DAYS = int(os.environ.get("GOOGLE_RECONCILE_LOOKBACK_DAYS", "3"))


def _mark_revoked(db, conn: GoogleConnection, exc: Exception) -> None:
    conn.status = "revoked"
    conn.last_error = f"Google access was revoked or expired - please reconnect. ({exc})"[:1000]
    db.commit()
    log.warning("google connection %s revoked: %s", conn.id, exc)


def _queue_ingestion(db, conn: GoogleConnection, recording: dict) -> None:
    name = recording["name"]
    if db.scalar(select(RecordingIngestion.id).where(RecordingIngestion.recording_name == name)):
        return
    ing = RecordingIngestion(
        user_id=conn.user_id,
        recording_name=name,
        drive_file_id=(recording.get("driveDestination") or {}).get("file"),
    )
    db.add(ing)
    try:
        db.commit()
    except IntegrityError:  # another worker queued it first
        db.rollback()
        return
    ingest_recording.delay(ing.id)


@celery_app.task(name="handle_recording_event")
def handle_recording_event(recording_name: str) -> None:
    """A push event told us a recording exists. Find which connected account owns it."""
    db = SessionLocal()
    try:
        for conn in db.scalars(select(GoogleConnection).where(GoogleConnection.status == "active")):
            try:
                token = google_api.access_token(conn)
            except google_api.GoogleAuthError as exc:
                _mark_revoked(db, conn, exc)
                continue
            recording = google_api.get_recording(token, recording_name)
            if recording:  # None means this account cannot see it
                _queue_ingestion(db, conn, recording)
                return
        log.info("no connected account can see %s", recording_name)
    finally:
        db.close()


@celery_app.task(name="reconcile_google_meet")
def reconcile_google_meet(user_id: int | None = None) -> None:
    """Polls Meet for recent finished recordings. Runs on a schedule and on demand."""
    db = SessionLocal()
    try:
        query = select(GoogleConnection).where(GoogleConnection.status == "active")
        if user_id is not None:
            query = query.where(GoogleConnection.user_id == user_id)
        since = google_api.now() - timedelta(days=RECONCILE_LOOKBACK_DAYS)
        for conn in db.scalars(query):
            try:
                token = google_api.access_token(conn)
                for conference in google_api.list_conferences(token, since):
                    for rec in google_api.list_recordings(token, conference["name"]):
                        if rec.get("state") == "FILE_GENERATED":
                            _queue_ingestion(db, conn, rec)
            except google_api.GoogleAuthError as exc:
                _mark_revoked(db, conn, exc)
            except Exception:
                db.rollback()
                log.exception("reconcile failed for connection %s", conn.id)
    finally:
        db.close()


@celery_app.task(name="renew_google_subscriptions")
def renew_google_subscriptions() -> None:
    """Creates / renews Workspace Events subscriptions. No-op without GOOGLE_PUBSUB_TOPIC."""
    if not google_api.PUBSUB_TOPIC:
        return
    db = SessionLocal()
    try:
        for conn in db.scalars(select(GoogleConnection).where(GoogleConnection.status == "active")):
            due = (
                conn.subscription_name is None
                or conn.subscription_expires_at is None
                or conn.subscription_expires_at < google_api.soon(24)
            )
            if not due:
                continue
            try:
                token = google_api.access_token(conn)
                if conn.subscription_name:
                    conn.subscription_expires_at = google_api.renew_subscription(
                        token, conn.subscription_name
                    )
                else:
                    sub = google_api.create_subscription(token, conn.google_email)
                    conn.subscription_name = sub["name"]
                    conn.subscription_expires_at = sub["expire_time"]
                db.commit()
            except google_api.GoogleAuthError as exc:
                _mark_revoked(db, conn, exc)
            except Exception as exc:  # polling still covers us
                db.rollback()
                conn.last_error = f"Push subscription failed: {exc}"[:1000]
                db.commit()
                log.exception("subscription failed for connection %s", conn.id)
    finally:
        db.close()


@celery_app.task(name="ingest_recording", bind=True, max_retries=6)
def ingest_recording(self, ingestion_id: int) -> None:
    """Downloads one Meet recording from Drive, then hands it to the normal pipeline."""
    db = SessionLocal()
    try:
        ing = db.get(RecordingIngestion, ingestion_id)
        if ing is None or ing.status == "done":
            return
        conn = db.scalar(select(GoogleConnection).where(GoogleConnection.user_id == ing.user_id))
        if conn is None or conn.status != "active":
            ing.status, ing.error = "failed", "Google account is not connected"
            db.commit()
            return

        try:
            token = google_api.access_token(conn)
        except google_api.GoogleAuthError as exc:
            _mark_revoked(db, conn, exc)
            ing.status, ing.error = "failed", "Google access revoked"
            db.commit()
            return

        recording = google_api.get_recording(token, ing.recording_name)
        file_id = ((recording or {}).get("driveDestination") or {}).get("file")
        if not recording or recording.get("state") != "FILE_GENERATED" or not file_id:
            # Google may still be writing the file. Back off: 1, 2, 3 ... minutes.
            raise self.retry(countdown=60 * (self.request.retries + 1))

        ing.drive_file_id = file_id
        started = google_api._parse_time(recording.get("startTime"))
        meeting = Meeting(
            owner_id=ing.user_id,
            title=f"Google Meet {started:%Y-%m-%d %H:%M}" if started else "Google Meet recording",
            original_filename=f"{ing.recording_name.split('/')[-1]}.mp4",
            status="downloading",
            source="google_meet",
            meeting_date=started,
            external_id=ing.recording_name,
        )
        db.add(meeting)
        db.commit()
        ing.meeting_id = meeting.id
        db.commit()

        user_dir = UPLOAD_DIR / str(ing.user_id)
        user_dir.mkdir(parents=True, exist_ok=True)
        dest = user_dir / f"{uuid.uuid4().hex}.mp4"
        try:
            size = google_api.download_drive_file(token, file_id, dest)
            if size == 0:
                raise RuntimeError("Downloaded file is empty")
        except Exception as exc:
            dest.unlink(missing_ok=True)
            set_status(db, meeting, "failed", error=f"Could not download recording: {exc}"[:1000])
            ing.status, ing.error = "failed", str(exc)[:1000]
            db.commit()
            return

        meeting.file_path = str(dest)
        set_status(db, meeting, "uploaded")
        ing.status = "done"
        db.commit()
        process_meeting.delay(meeting.id)
    finally:
        db.close()
