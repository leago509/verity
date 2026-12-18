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
from app.pipeline.transcribe import Segment, Word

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


def words(text, start, each=0.5):
    """'a b' -> timed words, one every `each` seconds"""
    return [Word(start + i * each, start + (i + 1) * each, f" {w}") for i, w in enumerate(text.split())]


def lines(result):
    return [(who, s.text) for s, who in zip(result.segments, result.speakers)]


def test_a_block_with_two_speakers_is_cut_where_the_speaker_changes():
    block = Segment(0, 5, "Can you send it? Yes, by Friday. Great, thanks.", words=words("Can you send it? Yes, by Friday. Great, thanks.", 0))
    turns = [Turn(0, 2, "SPEAKER_01"), Turn(2, 3.5, "SPEAKER_00"), Turn(3.5, 5, "SPEAKER_01")]
    result = diarize.label_segments([block], turns)
    assert lines(result) == [
        ("Speaker 1", "Can you send it?"), ("Speaker 2", "Yes, by Friday."), ("Speaker 1", "Great, thanks.")]
    assert [(s.start, s.end) for s in result.segments] == [(0, 2), (2, 3.5), (3.5, 4.5)]
    assert result.notice is None


def test_a_block_with_one_speaker_is_left_alone():
    block = Segment(0, 2, "All one person here.", words=words("All one person here.", 0))
    result = diarize.label_segments([block], [Turn(0, 2, "A")])
    assert result.segments == [block] and result.speakers == ["Speaker 1"]


def test_short_reply_keeps_its_own_speaker_but_a_wobble_does_not():
    block = Segment(0, 2, "one two three four", words=words("one two three four", 0))
    reply = [Turn(0, 1, "A"), Turn(1, 1.5, "B"), Turn(1.5, 2, "A")]
    assert [who for who, _ in lines(diarize.label_segments([block], reply))] == ["Speaker 1", "Speaker 2", "Speaker 1"]
    wobble = [Turn(0, 1.2, "A"), Turn(1.2, 1.3, "B"), Turn(1.3, 2, "A")]
    assert diarize.label_segments([block], wobble).speakers == ["Speaker 1"]


def test_a_word_in_two_pieces_is_never_cut():
    block = Segment(0, 1.5, "the half-hour", words=[Word(0, .5, " the"), Word(.5, 1, " half"), Word(1, 1.5, "-hour")])
    assert lines(diarize.label_segments([block], [Turn(0, 1, "A"), Turn(1, 2, "B")])) == [("Speaker 1", "the half-hour")]


def test_languages_without_spaces_are_still_cut():
    block = Segment(0, 2, "\u4f60\u597d\u518d\u89c1", words=[Word(0, 1, "\u4f60\u597d"), Word(1, 2, "\u518d\u89c1")])
    assert len(diarize.label_segments([block], [Turn(0, 1, "A"), Turn(1, 2, "B")]).segments) == 2


def test_without_word_times_the_main_speaker_gets_the_whole_segment():
    turns = [Turn(0, 4, "SPEAKER_01"), Turn(4, 9, "SPEAKER_00")]
    segs = [Segment(0, 3, "a"), Segment(3, 6, "b"), Segment(6, 9, "c")]
    # "b" overlaps SPEAKER_01 for 1s and SPEAKER_00 for 2s
    assert diarize.label_segments(segs, turns).speakers == ["Speaker 1", "Speaker 2", "Speaker 2"]


def test_speech_near_a_turn_gets_its_speaker_and_far_away_is_unknown():
    turns = [Turn(0, 2, "A"), Turn(20, 22, "B")]
    segs = [Segment(2.5, 3, "near A"), Segment(10, 11, "nobody"), Segment(18.5, 19.5, "near B")]
    assert diarize.label_segments(segs, turns).speakers == ["Speaker 1", None, "Speaker 2"]


def test_no_turns_means_no_speakers_and_a_notice():
    result = diarize.label_segments([Segment(0, 1, "x")], [])
    assert result.speakers == [None] and result.notice == diarize.NOTICE_NONE


def test_speakers_off_without_a_token(monkeypatch):
    monkeypatch.setattr(diarize, "HF_TOKEN", "")
    result = diarize.label_speakers(Path("x.wav"), [Segment(0, 1, "x")])
    assert result.speakers == [None] and result.notice == diarize.NOTICE_OFF


def test_speakers_survive_a_model_failure(monkeypatch):
    monkeypatch.setattr(diarize, "HF_TOKEN", "hf_test")

    def boom(wav):
        raise RuntimeError("gated model, no access")

    monkeypatch.setattr(diarize, "diarize", boom)
    result = diarize.label_speakers(Path("x.wav"), [Segment(0, 1, "x")])
    assert result.speakers == [None] and result.notice == diarize.NOTICE_FAILED
    assert "gated" not in result.notice  # the technical reason stays in the log


@needs_ffmpeg
def test_process_meeting_saves_the_cut_lines_and_the_api_shows_them(tmp_path, work_dir, monkeypatch):
    from app.meetings import to_detail

    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, [
        Segment(0, 2, "Hi all. Hello.", words=words("Hi all. Hello.", 0)), Segment(30, 31, "Mumble.")])
    monkeypatch.setattr(diarize, "HF_TOKEN", "hf_test")
    monkeypatch.setattr(diarize, "diarize", lambda wav: [Turn(0, 1, "B"), Turn(1, 2, "A")])
    for _ in range(2):  # a rerun replaces the lines
        tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    meeting = db.get(Meeting, mid)
    assert meeting.status == "done"
    assert [(s.idx, s.speaker, s.text) for s in meeting.segments] == [
        (0, "Speaker 1", "Hi all."), (1, "Speaker 2", "Hello."), (2, None, "Mumble.")]
    detail = to_detail(meeting)
    assert [t.speaker for t in detail.transcript] == ["Speaker 1", "Speaker 2", "Unknown speaker"]
    assert detail.speaker_notice is None
    db.close()


def test_warm_up_never_fails_and_only_loads_what_is_switched_on(monkeypatch):
    loaded = []

    def broken():
        raise OSError("no network")

    monkeypatch.setattr(tasks.transcribe, "get_batched", lambda: loaded.append("whisper"))
    monkeypatch.setattr(tasks.names, "get_nlp", broken)
    monkeypatch.setattr(diarize, "get_pipeline", lambda: loaded.append("speakers"))
    monkeypatch.setattr(diarize, "HF_TOKEN", "")
    monkeypatch.setattr(tasks.minutes, "OLLAMA_URL", "")
    assert tasks.warm_up.apply().successful() and loaded == ["whisper"]
    monkeypatch.setattr(diarize, "HF_TOKEN", "hf_test")
    tasks.warm_up.apply()
    assert loaded == ["whisper", "whisper", "speakers"]


# --- benchmark: speaker accuracy -------------------------------------------

def test_speaker_error_counts_wrong_and_unlabelled_time():
    from app.bench import speaker_error

    truth = [(0, 5, "May"), (5, 10, "Fathima")]
    assert speaker_error(truth, [(0, 5, "Speaker 2"), (5, 10, "Speaker 1")]) == (0, 0)  # names do not matter
    assert speaker_error(truth, [(0, 10, "Speaker 1")]) == (0.5, 0)  # two people merged into one
    assert speaker_error(truth, [(0, 5, "Speaker 1"), (5, 10, None)]) == (0, 0.5)
    both = [(0, 6, "May"), (4, 10, "Fathima")]  # 4-6 s: both talk, so it is not counted
    assert speaker_error(both, [(0, 6, "a"), (6, 10, "b")]) == (0, 0)


def test_read_speakers_accepts_audacity_labels(tmp_path):
    from app.bench import read_speakers

    f = tmp_path / "labels.txt"
    f.write_text("0.0\t4.2\tMay Myat\n\\\t100\t200\n4.2  5.0  Fathima\n\n")
    assert read_speakers(f) == [(0.0, 4.2, "May Myat"), (4.2, 5.0, "Fathima")]
    f.write_text("0.0 oops May")
    with pytest.raises(SystemExit, match="line 1"):
        read_speakers(f)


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
    assert m.speaker_notice == diarize.NOTICE_OFF
    db.close()
