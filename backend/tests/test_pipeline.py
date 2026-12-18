"""Pipeline tests. ffmpeg is real (generates and converts tiny audio files); the speech model
is replaced by a stand-in, so these tests run in seconds and need no model download."""

import shutil
import subprocess
from pathlib import Path

import pytest

from app import tasks
from app.db import SessionLocal
from app.models import Meeting, MeetingPart, TranscriptSegment, User
from app.pipeline import PipelineError, audio
from app.pipeline.transcribe import Segment

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def make_tone(path: Path, seconds: float, freq: int = 440) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}", str(path)],
        check=True,
    )
    return path


# ---------- audio stage ----------

def test_build_command_single_and_multiple_parts():
    single = audio.build_command([Path("a.mp3")], Path("out.wav"))
    assert "-filter_complex" not in single and single[-1] == "out.wav"
    joined = audio.build_command([Path("a.mp3"), Path("b.mp3")], Path("out.wav"))
    assert "concat=n=2:v=0:a=1[a]" in " ".join(joined)


@needs_ffmpeg
def test_prepare_audio_converts_to_16k_mono_wav(tmp_path):
    src = make_tone(tmp_path / "in.mp3", 2)
    duration = audio.prepare_audio([src], tmp_path / "out.wav")
    assert 1.8 < duration < 2.3
    info = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels",
         "-of", "csv=p=0", str(tmp_path / "out.wav")], capture_output=True, text=True).stdout.strip()
    assert info == "16000,1"


@needs_ffmpeg
def test_prepare_audio_joins_parts_in_order(tmp_path):
    a = make_tone(tmp_path / "a.mp3", 1.5)
    b = make_tone(tmp_path / "b.wav", 2.5, freq=880)
    duration = audio.prepare_audio([a, b], tmp_path / "out.wav")
    assert 3.8 < duration < 4.3


@needs_ffmpeg
def test_video_without_audio_track_is_a_clear_error(tmp_path):
    silent_video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
                    "-pix_fmt", "yuv420p", str(silent_video)], check=True)
    with pytest.raises(PipelineError, match="No audio track"):
        audio.prepare_audio([silent_video], tmp_path / "out.wav")


def test_missing_and_garbage_files_are_clear_errors(tmp_path):
    with pytest.raises(PipelineError, match="missing"):
        audio.prepare_audio([tmp_path / "nope.mp3"], tmp_path / "out.wav")
    if shutil.which("ffmpeg"):
        junk = tmp_path / "junk.mp3"
        junk.write_bytes(b"this is not audio")
        with pytest.raises(PipelineError, match="No audio track"):  # not media at all
            audio.prepare_audio([junk], tmp_path / "out.wav")


# ---------- process_meeting ----------

@pytest.fixture
def work_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, "WORK_DIR", tmp_path / "work")
    return tmp_path / "work"


def make_meeting(tmp_path, n_parts=1) -> int:
    db = SessionLocal()
    user = User(email="p@example.com", hashed_password="x")
    db.add(user)
    db.flush()
    meeting = Meeting(owner_id=user.id, title="Pipeline", file_path="", status="uploaded")
    files = []
    for i in range(n_parts):
        f = make_tone(tmp_path / f"part{i}.mp3", 1 + i)
        files.append(f)
        meeting.parts.append(MeetingPart(idx=i, file_path=str(f)))
    meeting.file_path = str(files[0])
    db.add(meeting)
    db.commit()
    mid = meeting.id
    db.close()
    return mid


def fake_transcriber(monkeypatch, segments):
    calls = []

    def fake(wav):
        calls.append(Path(wav))
        assert Path(wav).exists()  # the audio really was prepared before transcription
        return segments

    monkeypatch.setattr(tasks.transcribe, "transcribe", fake)
    return calls


@needs_ffmpeg
def test_process_meeting_saves_transcript_and_finishes(tmp_path, work_dir, monkeypatch):
    mid = make_meeting(tmp_path, n_parts=2)
    calls = fake_transcriber(monkeypatch, [Segment(0.0, 2.5, "Hello everyone."), Segment(2.5, 5.0, "Let's start.")])

    tasks.process_meeting.apply(args=[mid])

    db = SessionLocal()
    meeting = db.get(Meeting, mid)
    assert meeting.status == "done" and meeting.error is None
    assert [(s.idx, s.start_s, s.text) for s in meeting.segments] == [(0, 0.0, "Hello everyone."), (1, 2.5, "Let's start.")]
    db.close()
    assert len(calls) == 1
    assert not work_dir.joinpath(str(mid)).exists()  # scratch audio cleaned up


@needs_ffmpeg
def test_rerunning_replaces_the_transcript_instead_of_duplicating(tmp_path, work_dir, monkeypatch):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, [Segment(0, 1, "One."), Segment(1, 2, "Two.")])
    tasks.process_meeting.apply(args=[mid])
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    assert db.query(TranscriptSegment).filter_by(meeting_id=mid).count() == 2
    db.close()


@needs_ffmpeg
def test_no_speech_fails_with_a_readable_reason(tmp_path, work_dir, monkeypatch, client, auth):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, [])
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    meeting = db.get(Meeting, mid)
    assert meeting.status == "failed" and "No speech" in meeting.error
    db.close()


@needs_ffmpeg
def test_unexpected_crash_marks_failed_and_still_raises(tmp_path, work_dir, monkeypatch):
    mid = make_meeting(tmp_path)

    def boom(wav):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(tasks.transcribe, "transcribe", boom)
    result = tasks.process_meeting.apply(args=[mid])
    assert result.failed()  # celery sees the crash
    db = SessionLocal()
    meeting = db.get(Meeting, mid)
    assert meeting.status == "failed" and "model exploded" in meeting.error
    db.close()


def test_missing_meeting_is_skipped_quietly(work_dir):
    assert tasks.process_meeting.apply(args=[99999]).successful()


def test_google_meet_meeting_without_parts_uses_file_path(tmp_path, work_dir, monkeypatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    db = SessionLocal()
    user = User(email="g@example.com", hashed_password="x")
    db.add(user)
    db.flush()
    f = make_tone(tmp_path / "meet.mp3", 1)
    meeting = Meeting(owner_id=user.id, title="Meet", file_path=str(f), status="uploaded", source="google_meet")
    db.add(meeting)
    db.commit()
    mid = meeting.id
    db.close()
    fake_transcriber(monkeypatch, [Segment(0, 1, "Hi.")])
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    assert db.get(Meeting, mid).status == "done"
    db.close()


# --- names mentioned -------------------------------------------------------

def spacy_ready():
    try:
        import spacy

        spacy.load("en_core_web_sm")
        return True
    except Exception:
        return False


needs_spacy = pytest.mark.skipif(not spacy_ready(), reason="spaCy model not installed")


@needs_spacy
def test_find_names_lists_names_even_when_the_tagger_is_unsure():
    from app.pipeline import names

    found = names.find_names([
        "Okay so Capri will handle the backend and Abdullah will do the frontend.",
        "Thanks Leago, can you share the report with Dr. Aisha on Monday?",
        "Hi Capri, how are you today?",
    ])
    assert found[0] == "Capri"  # said twice, so listed first
    for expected in ("Abdullah", "Leago", "Aisha"):
        assert expected in found
    for noise in ("Hi", "Dr", "Monday", "Okay", "Thanks"):
        assert noise not in found


def test_find_names_never_breaks_the_meeting_when_the_model_is_missing(monkeypatch):
    from app.pipeline import names

    def boom():
        raise OSError("model not installed")

    monkeypatch.setattr(names, "get_nlp", boom)
    assert names.find_names(["Capri said hello."]) == []


@needs_ffmpeg
def test_process_meeting_stores_mentioned_names(tmp_path, work_dir, monkeypatch):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, [Segment(0, 2, "Thanks Capri.")])
    monkeypatch.setattr(tasks.names, "find_names", lambda texts: ["Capri"])
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    assert db.get(Meeting, mid).mentioned_names == ["Capri"]
    db.close()


# --- speaker labels --------------------------------------------------------

from app.pipeline import diarize  # noqa: E402
from app.pipeline.diarize import Turn  # noqa: E402


def test_label_segments_uses_the_speaker_who_talks_most_and_numbers_by_first_appearance():
    turns = [Turn(0, 4, "SPEAKER_01"), Turn(4, 9, "SPEAKER_00")]
    segs = [Segment(0, 3, "a"), Segment(3, 6, "b"), Segment(6, 9, "c")]
    # "b" overlaps SPEAKER_01 for 1s and SPEAKER_00 for 2s
    assert diarize.label_segments(segs, turns) == ["Speaker 1", "Speaker 2", "Speaker 2"]


def test_label_segments_gives_a_gap_to_the_nearest_speaker():
    turns = [Turn(0, 2, "A"), Turn(10, 12, "B")]
    assert diarize.label_segments([Segment(3, 4, "x"), Segment(8, 9, "y")], turns) == ["Speaker 1", "Speaker 2"]


def test_label_segments_without_turns_is_all_none():
    assert diarize.label_segments([Segment(0, 1, "x")], []) == [None]


def test_speaker_labels_off_without_a_token(monkeypatch):
    monkeypatch.setattr(diarize, "HF_TOKEN", "")
    assert diarize.speaker_labels(Path("x.wav"), [Segment(0, 1, "x")]) == [None]


def test_speaker_labels_survive_a_model_failure(monkeypatch):
    monkeypatch.setattr(diarize, "HF_TOKEN", "hf_test")

    def boom(wav):
        raise RuntimeError("gated model, no access")

    monkeypatch.setattr(diarize, "diarize", boom)
    assert diarize.speaker_labels(Path("x.wav"), [Segment(0, 1, "x")]) == [None]


@needs_ffmpeg
def test_process_meeting_stores_speakers(tmp_path, work_dir, monkeypatch):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, [Segment(0, 2, "Hello."), Segment(2, 4, "Hi there.")])
    monkeypatch.setattr(diarize, "HF_TOKEN", "hf_test")
    monkeypatch.setattr(diarize, "diarize", lambda wav: [Turn(0, 2, "A"), Turn(2, 4, "B")])
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    meeting = db.get(Meeting, mid)
    assert meeting.status == "done"
    assert [s.speaker for s in meeting.segments] == ["Speaker 1", "Speaker 2"]
    db.close()


@needs_ffmpeg
def test_process_meeting_finishes_without_speakers_when_the_stage_is_off(tmp_path, work_dir, monkeypatch):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, [Segment(0, 2, "Hello.")])
    monkeypatch.setattr(diarize, "HF_TOKEN", "")
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    m = db.get(Meeting, mid)
    assert m.status == "done" and [s.speaker for s in m.segments] == [None]
    db.close()
