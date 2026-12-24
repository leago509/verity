"""Tests for stages 7-9 (index, minutes, claim checking). The embedding model, the LLM and the
NLI model are replaced by small stand-ins, so these run in seconds with no downloads."""

import json
import re

import numpy as np
import pytest

from app import tasks
from app.db import SessionLocal
from app.models import Evidence, Meeting, Statement
from app.pipeline import PipelineError, indexing, minutes, verify
from app.pipeline.indexing import SegmentRow
from app.pipeline.transcribe import Segment

from .test_pipeline import fake_transcriber, make_meeting, needs_ffmpeg, work_dir  # noqa: F401

WORDS = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "to", "is", "be", "will", "we", "and", "of", "on", "by", "it", "i", "speaker"}


def content(text: str) -> set[str]:
    return {w for w in WORDS.findall(text.lower()) if w not in STOP}


def fake_embed(texts):
    """Bag of words hashed into 64 numbers: texts sharing words come out similar."""
    out = np.zeros((len(texts), 64), dtype=np.float32)
    for i, t in enumerate(texts):
        for w in content(t):
            out[i, sum(map(ord, w)) % 64] += 1
        n = np.linalg.norm(out[i])
        if n:
            out[i] /= n
    return out


def fake_nli(pairs):
    """Judges the claim against the premise line that shares most of its words.
    Entailment = share of the claim's words on that line; a "not" on the line flips it."""
    res = []
    for premise, claim in pairs:
        words = content(claim)
        best = max(premise.split("\n"), key=lambda line: len(words & content(line)))
        share = len(words & content(best)) / max(1, len(words))
        if "not" in best.lower().split() and "not" not in claim.lower().split() and share > 0.5:
            res.append({"entailment": 0.02, "neutral": 0.08, "contradiction": 0.9})
        else:
            res.append({"entailment": share, "neutral": 1 - share, "contradiction": 0.0})
    return res


@pytest.fixture
def fake_models(monkeypatch):
    monkeypatch.setattr(indexing, "embed", fake_embed)
    monkeypatch.setattr(verify, "embed", fake_embed)
    monkeypatch.setattr(verify, "nli_scores", fake_nli)
    monkeypatch.setattr(indexing, "CHROMA_HOST", "")  # in-memory index


def rows(*texts, speaker="Speaker 1"):
    return [SegmentRow(i + 1, i * 5.0, i * 5.0 + 5, speaker, t) for i, t in enumerate(texts)]


# ---------- stage 7: chunks and index ----------

def test_chunks_overlap_and_keep_segment_ids(monkeypatch):
    monkeypatch.setattr(indexing, "CHUNK_SEGMENTS", 3)
    chunks = indexing.make_chunks(rows("a b", "c d", "e f", "g h", "i j"))
    assert [c.segment_ids for c in chunks] == [[1, 2, 3], [3, 4, 5]]
    assert chunks[0].text.startswith("Speaker 1: a b")


def test_chunks_respect_the_character_limit(monkeypatch):
    monkeypatch.setattr(indexing, "CHUNK_MAX_CHARS", 15)
    chunks = indexing.make_chunks(rows("x" * 10, "y" * 10, "z" * 10))
    assert all(len(c.segment_ids) == 1 for c in chunks) and len(chunks) == 3


def test_memory_index_returns_the_closest_chunk(fake_models, monkeypatch):
    monkeypatch.setattr(indexing, "CHUNK_SEGMENTS", 1)
    index = indexing.build_index(1, rows("budget review for marketing", "lunch menu pizza", "hiring two engineers"))
    hit = index.query(fake_embed(["engineers hiring plan"])[0], 1)[0]
    assert 3 in hit.chunk.segment_ids and hit.similarity > 0.5


def test_chroma_failure_falls_back_to_memory(fake_models, monkeypatch):
    monkeypatch.setattr(indexing, "CHROMA_HOST", "chroma")

    def broken(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr(indexing, "_chroma_index", broken)
    assert isinstance(indexing.build_index(1, rows("hello there")), indexing.MemoryIndex)


# ---------- stage 8: minutes ----------

def test_parse_minutes_cleans_placeholders_and_fences():
    raw = "```json\n" + json.dumps({
        "executive_summary": "We met.",
        "discussion_points": [{"topic": "Budget", "summary": "Costs rose."}, "Loose point"],
        "decisions": ["Ship in March", "Not stated"],
        "open_questions": [],
        "action_items": [
            {"task": "Send plan", "owner": "Not stated", "deadline": "N/A", "priority": "urgent"},
            {"task": "Book room", "owner": "Sara", "deadline": "Friday", "priority": "high"},
            {"task": ""},
        ],
    }) + "\n```"
    m = minutes.parse_minutes(raw)
    assert m.executive_summary == "We met."
    assert [(p.topic, p.summary) for p in m.discussion_points] == [("Budget", "Costs rose."), ("Discussion", "Loose point")]
    assert [d.text for d in m.decisions] == ["Ship in March"]
    a, b = m.action_items
    assert (a.owner, a.deadline, a.priority) == (None, None, None)
    assert (b.owner, b.deadline, b.priority) == ("Sara", "Friday", "HIGH")
    assert len(m.action_items) == 2


def test_parse_minutes_rejects_non_json():
    with pytest.raises(PipelineError, match="could not be read"):
        minutes.parse_minutes("Sure! Here are your minutes: ...")


def test_owners_and_deadlines_are_never_guessed():
    segs = rows("Sara will send the plan by Friday.", "This is urgent.", speaker="Speaker 2")
    m = minutes.Minutes(action_items=[
        minutes.ActionItem("Send plan", owner="Sara", deadline="by Friday", priority="HIGH"),
        minutes.ActionItem("Fix login", owner="John", deadline="next Tuesday", priority="LOW"),
        minutes.ActionItem("Review", owner="Speaker 2"),
    ])
    a, b, c = minutes.ground_action_items(m, segs).action_items
    assert (a.owner, a.deadline, a.priority) == ("Sara", "by Friday", "HIGH")
    assert (b.owner, b.deadline) == (None, None)  # John and Tuesday were never said
    assert c.owner == "Speaker 2"


def test_priority_dropped_when_nobody_talked_about_urgency():
    m = minutes.Minutes(action_items=[minutes.ActionItem("Send plan", priority="HIGH")])
    assert minutes.ground_action_items(m, rows("Sara sends the plan.")).action_items[0].priority is None


def test_long_meetings_are_split_and_merged(monkeypatch):
    monkeypatch.setattr(minutes, "ensure_model", lambda: None)
    monkeypatch.setattr(minutes, "WINDOW_CHARS", 60)
    prompts = []

    def chat(prompt):
        prompts.append(prompt)
        n = len(prompts)
        return json.dumps({"executive_summary": f"Part {n}.", "discussion_points": [], "decisions": ["Same decision"],
                           "open_questions": [f"Q{n}"], "action_items": []})

    monkeypatch.setattr(minutes, "_chat", chat)
    m = minutes.generate_minutes(rows("first part of the meeting talks", "second part keeps going on", "third"))
    assert len(prompts) >= 2 and "part 1 of" in prompts[0]
    assert m.executive_summary.startswith("Part 1. Part 2.")
    assert [d.text for d in m.decisions] == ["Same decision"]  # duplicates across parts removed


def test_unreadable_answer_is_retried_once(monkeypatch):
    monkeypatch.setattr(minutes, "ensure_model", lambda: None)
    answers = iter(["not json", json.dumps({"executive_summary": "Fine."})])
    monkeypatch.setattr(minutes, "_chat", lambda p: next(answers))
    assert minutes.generate_minutes(rows("hello")).executive_summary == "Fine."


# ---------- stage 9: claim checking ----------

def test_classify_rule():
    assert verify.classify(0.9, 0.9, 0.0, True) == ("supported", "ENTAILMENT")
    assert verify.classify(0.2, 0.9, 0.0, True) == ("partially_supported", "NEUTRAL")  # only the wide window
    assert verify.classify(0.5, 0.0, 0.0, True) == ("partially_supported", "NEUTRAL")
    assert verify.classify(0.1, 0.5, 0.9, True) == ("unsupported", "CONTRADICTION")  # close lines contradict
    assert verify.classify(0.1, 0.1, 0.1, True) == ("unsupported", "NEUTRAL")
    assert verify.classify(0.9, 0.9, 0.0, False) == ("unsupported", "NEUTRAL")


def test_split_claim():
    assert verify.split_claim("Peter invited Jennifer to a movie, and they agreed to meet at 6:30 PM.") == [
        "Peter invited Jennifer to a movie.", "they agreed to meet at 6:30 PM."]
    assert verify.split_claim("Peter needs to pick up paper, and ink.") == ["Peter needs to pick up paper and ink."]
    assert verify.split_claim("We met.") == ["We met."]


def test_compound_claim_is_only_as_strong_as_its_weakest_part(fake_models):
    index = indexing.build_index(1, meeting_rows())
    v = verify.verify_claim("She is thinking about applying to this college, and the budget was approved by the board.", index)
    assert v.classification == "unsupported"


def test_support_only_in_the_wide_window_is_partial(fake_models, monkeypatch):
    """Facts from two lines 30 s apart: each wide window sees both, the close lines do not."""
    rows = [
        SegmentRow(1, 0, 5, None, "Lucy wants to apply to college."),
        SegmentRow(2, 5, 10, None, "Weather is nice."),
        SegmentRow(3, 10, 15, None, "Lunch was pizza."),
        SegmentRow(4, 15, 20, None, "Traffic was bad."),
        SegmentRow(5, 20, 25, None, "Nelson has an office downstairs."),
    ]
    monkeypatch.setattr(verify, "TOP_K", 0)  # only the cited time
    index = indexing.build_index(1, rows)
    v = verify.verify_claim("Lucy wants to apply and Nelson has an office.", index, times=[0.0])
    assert v.classification == "partially_supported"


def test_split_sentences():
    assert verify.split_sentences("We met. Costs rose 5.5% in Q3! Next steps? ok") == [
        "We met.", "Costs rose 5.5% in Q3!", "Next steps? ok"]


def test_verify_claim_labels_and_points_to_segments(fake_models):
    index = indexing.build_index(1, rows(
        "Authentication is available but not connected yet",
        "The login page and registration page are done",
        "We ordered pizza for lunch",
        "The budget meeting moved to Thursday",
    ))
    ok = verify.verify_claim("The registration page and login page are done", index)
    assert ok.classification == "supported" and ok.nli_label == "ENTAILMENT"
    assert ok.evidence[0][0] == 2  # the matching line comes first
    assert 3 not in [seg for seg, _, _ in ok.evidence]  # the pizza line in the same chunk is left out

    contra = verify.verify_claim("Authentication is available and connected", index)
    assert contra.classification == "unsupported" and contra.nli_label == "CONTRADICTION"

    none = verify.verify_claim("Quarterly revenue doubled", index)
    assert none.classification == "unsupported" and none.evidence == []


# ---------- the whole worker job ----------

MINUTES_JSON = json.dumps({
    "executive_summary": "The login page and registration page are done. Revenue doubled this quarter.",
    "discussion_points": [{"topic": "Auth", "summary": "Authentication is available but not connected yet"}],
    "decisions": ["Launch on Friday"],
    "open_questions": ["Who tests the upload page?"],
    "action_items": [
        {"task": "Sara connects authentication to the frontend", "owner": "Sara", "deadline": "Friday", "priority": None},
        {"task": "Write the report", "owner": "Michael", "deadline": "next month", "priority": "HIGH"},
    ],
})

TRANSCRIPT = [
    Segment(0, 4, "The login page and registration page are done."),
    Segment(4, 9, "Authentication is available but not connected yet."),
    Segment(9, 14, "Sara connects authentication to the frontend."),
    Segment(14, 18, "We launch on Friday then."),
    Segment(18, 22, "Who tests the upload page?"),
]


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setattr(minutes, "OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(minutes, "ensure_model", lambda: None)
    monkeypatch.setattr(minutes, "_chat", lambda prompt: MINUTES_JSON)


@needs_ffmpeg
def test_process_meeting_writes_minutes_and_checks_every_statement(tmp_path, work_dir, monkeypatch, fake_models, llm):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    statuses = []
    real = tasks.set_status
    monkeypatch.setattr(tasks, "set_status", lambda db, m, s, error=None: (statuses.append(s), real(db, m, s, error)))

    tasks.process_meeting.apply(args=[mid])

    assert statuses == ["processing", "transcribing", "indexing", "summarising", "verifying", "done"]
    db = SessionLocal()
    meeting = db.get(Meeting, mid)
    sts = meeting.statements
    assert [s.kind for s in sts] == ["summary", "summary", "discussion_point", "decision", "open_question",
                                     "action_item", "action_item"]
    checked = [s for s in sts if s.kind != "open_question"]
    assert all(s.verdict in ("supported", "partially_supported", "unsupported") for s in checked)
    assert [s.verdict for s in sts if s.kind == "open_question"] == [None]  # questions are not checked
    by_text = {s.text: s for s in sts}
    assert by_text["The login page and registration page are done."].verdict == "supported"
    assert by_text["Revenue doubled this quarter."].verdict == "unsupported"
    assert by_text["Revenue doubled this quarter."].evidence == []
    seg_ids = {s.id for s in meeting.segments}
    assert all(e.segment_id in seg_ids for s in sts for e in s.evidence)
    sara, michael = [s for s in sts if s.kind == "action_item"]
    assert (sara.assignee, sara.due) == ("Sara", "Friday")
    assert (michael.assignee, michael.due, michael.priority) == (None, None, None)  # never guessed
    db.close()


def test_detail_api_shows_the_generated_minutes(tmp_path, work_dir, monkeypatch, fake_models, llm, client, auth):
    from .test_api import audio

    def fake_audio(parts, wav):
        wav.parent.mkdir(parents=True, exist_ok=True)
        wav.write_bytes(b"")
        return 22.0

    monkeypatch.setattr(tasks.audio, "prepare_audio", fake_audio)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    mid = int(client.post("/upload", headers=auth, files=audio(), data={"title": "T"}).json()["meeting_id"])
    tasks.process_meeting.apply(args=[mid])

    d = client.get(f"/meetings/{mid}", headers=auth).json()
    assert d["status"] == "COMPLETE"
    assert d["minutes"]["executive_summary"].startswith("The login page")
    assert d["minutes"]["discussion_points"] == [{"topic": "Auth", "summary": "Authentication is available but not connected yet"}]
    assert d["minutes"]["open_questions"] == ["Who tests the upload page?"]
    assert len(d["claims"]) == 6  # every statement except the open question
    assert {c["nli_label"] for c in d["claims"]} <= {"ENTAILMENT", "NEUTRAL", "CONTRADICTION"}
    first = d["action_items"][0]
    assert first["owner"] == "Sara" and first["timestamp_ref"] >= 0
    assert d["action_items"][1]["owner"] is None and d["action_items"][1]["priority"] is None


@needs_ffmpeg
def test_rerun_replaces_minutes(tmp_path, work_dir, monkeypatch, fake_models, llm):
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    tasks.process_meeting.apply(args=[mid])
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    assert db.query(Statement).filter_by(meeting_id=mid).count() == 7
    live = {s.id for s in db.query(Statement)}
    assert all(e.statement_id in live for e in db.query(Evidence))
    db.close()


@needs_ffmpeg
def test_llm_down_fails_with_reason_but_keeps_transcript(tmp_path, work_dir, monkeypatch, fake_models):
    monkeypatch.setattr(minutes, "OLLAMA_URL", "http://127.0.0.1:9")  # nothing listens there
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    m = db.get(Meeting, mid)
    assert m.status == "failed" and "Ollama" in m.error
    assert len(m.segments) == len(TRANSCRIPT)
    db.close()


@needs_ffmpeg
def test_without_ollama_the_meeting_finishes_with_transcript_only(tmp_path, work_dir, monkeypatch):
    monkeypatch.setattr(minutes, "OLLAMA_URL", "")
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    m = db.get(Meeting, mid)
    assert m.status == "done" and m.statements == []
    db.close()


# ---------- cited times ----------

def test_times_are_read_from_mm_ss_strings():
    assert minutes._times(["01:05", "[2:30]", "1:02:03", 7, "soon"]) == [65.0, 150.0, 3723.0, 7.0]
    assert minutes._times("00:10") == [10.0]


def test_parse_reads_points_with_times():
    m = minutes.parse_minutes(json.dumps({
        "executive_summary": [{"text": "We met.", "times": ["00:05"]}, {"text": "Costs rose.", "times": []}],
        "decisions": [{"text": "Ship Friday", "times": ["01:00", "01:10"]}],
        "action_items": [{"task": "Send plan", "owner": None, "deadline": None, "priority": None, "times": ["00:30"]}],
    }))
    assert [(p.text, p.times) for p in m.summary] == [("We met.", [5.0]), ("Costs rose.", [])]
    assert m.executive_summary == "We met. Costs rose."
    assert m.decisions[0].times == [60.0, 70.0]
    assert m.action_items[0].times == [30.0]


MEETING = [
    "Good afternoon, Professor Nelson.",
    "This is my friend Lucy.",
    "She is thinking about applying to this college.",
    "Hello, Lucy, a pleasure to meet you.",
    "Please stop by my office next week.",
    "Mr. Nelson, I'd like you to meet Dr. Williams.",
    "Nice to meet you, Dr. Williams.",
    "Dr. Williams just finished a book on trade.",
    "The weather is freezing outside.",
    "Can we go inside?",
]


def meeting_rows():
    return [SegmentRow(i + 1, i * 5.0, i * 5.0 + 5, None, t) for i, t in enumerate(MEETING)]


def test_cited_time_finds_the_line_search_misses(fake_models, monkeypatch):
    """The meeting 12 case: the claim mentions Nelson and Lucy, the line that backs it does not."""
    monkeypatch.setattr(verify, "WINDOW_BEFORE", 0)
    monkeypatch.setattr(verify, "WINDOW_AFTER", 0)
    index = indexing.build_index(1, meeting_rows())
    claim = "Lucy should stop by the office next week."
    with_time = verify.verify_claim(claim, index, times=[20.0])  # line 5 starts at 0:20
    assert with_time.classification != "unsupported"
    assert with_time.evidence[0][0] == 5


def test_window_adds_context_around_a_spot():
    rows = meeting_rows()
    win = verify._window(rows, 40.0, 40.0)  # 15 s before (0:25), 25 s after (1:05)
    assert [s.id for s in win] == [5, 6, 7, 8, 9, 10]


def test_window_is_trimmed_to_fit_the_model(monkeypatch):
    monkeypatch.setattr(verify, "MAX_PREMISE_CHARS", 80)
    win = verify._window(meeting_rows(), 20.0, 20.0)
    assert sum(len(s.line()) + 1 for s in win) <= 80
    assert 5 in [s.id for s in win]  # the centre line is kept


def test_made_up_claim_with_a_cited_time_is_still_unsupported(fake_models):
    index = indexing.build_index(1, meeting_rows())
    v = verify.verify_claim("The budget was approved by the board.", index, times=[20.0])
    assert v.classification == "unsupported"


# ---------- Google login that can't be read ----------

def test_unreadable_google_login_is_an_auth_error_not_a_crash():
    from types import SimpleNamespace

    from app import google_api

    with pytest.raises(google_api.GoogleAuthError, match="can't be read"):
        google_api.access_token(SimpleNamespace(refresh_token_enc="not-a-valid-token"))


def test_disconnect_works_even_if_the_saved_login_cant_be_read(client, auth, monkeypatch):
    from app import google_api
    from app.models import GoogleConnection, User

    monkeypatch.setattr(google_api, "revoke", lambda token: None)
    db = SessionLocal()
    user = db.query(User).one()
    db.add(GoogleConnection(user_id=user.id, google_email="x@example.com", refresh_token_enc="garbage"))
    db.commit()
    db.close()
    assert client.delete("/integrations/google-meet", headers=auth).status_code == 204
    db = SessionLocal()
    assert db.query(GoogleConnection).count() == 0
    db.close()


# ---------- overview statements, CPU settings, benchmark helpers ----------

def test_overview_statements_are_recognised():
    assert verify.is_overview("The meeting covered introductions, the weather and printer paper.")
    assert verify.is_overview("This discussion focused on the launch date.")
    assert not verify.is_overview("The meeting ended with Peter apologising and leaving.")
    assert not verify.is_overview("Jennifer asked Peter to pick up printer paper.")


@needs_ffmpeg
def test_overview_summary_lines_are_shown_but_not_checked(tmp_path, work_dir, monkeypatch, fake_models):
    monkeypatch.setattr(minutes, "OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(minutes, "ensure_model", lambda: None)
    monkeypatch.setattr(minutes, "_chat", lambda p: json.dumps({
        "executive_summary": [{"text": "The meeting covered college applications and the weather.", "times": []},
                              {"text": "The login page and registration page are done.", "times": ["00:00"]}],
    }))
    mid = make_meeting(tmp_path)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    tasks.process_meeting.apply(args=[mid])
    db = SessionLocal()
    sts = db.get(Meeting, mid).statements
    assert [s.verdict for s in sts] == [None, "supported"]
    db.close()


def test_cpu_threads_setting(monkeypatch):
    from app.pipeline import cpu

    monkeypatch.setenv("CPU_THREADS", "3")
    assert cpu.cpu_threads() == 3
    monkeypatch.setenv("CPU_THREADS", "0")
    assert cpu.cpu_threads() >= 1


def test_tune_sets_batch_sizes_and_window_step():
    from types import SimpleNamespace

    from app.pipeline import diarize

    seg = SimpleNamespace(duration=10.0, step=1.0)
    p = SimpleNamespace(_segmentation=seg, segmentation_batch_size=1, embedding_batch_size=1, segmentation_step=0.1)
    diarize.tune(p, 32, 0.25, 6)
    assert (p.segmentation_batch_size, p.embedding_batch_size) == (32, 6)
    assert seg.step == 2.5 and p.segmentation_step == 0.25


def test_same_speaker_matches_labels_across_runs():
    from app.bench import same_speaker, same_words

    ref = ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]
    assert same_speaker(ref, ["Speaker 2", "Speaker 1", "Speaker 2", "Speaker 1"]) == 1.0  # names swapped only
    assert same_speaker(ref, ["Speaker 1", "Speaker 1", "Speaker 1", "Speaker 2"]) == 0.75
    assert same_words(["Hello there"], ["hello there"]) == 1.0


def test_transcribe_uses_batched_decoding_when_asked(monkeypatch, tmp_path):
    import wave
    from types import SimpleNamespace

    import numpy as np

    from app.pipeline import transcribe as tr

    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000)
        f.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
    calls = []

    class Fake:
        def __init__(self, name):
            self.name = name

        def transcribe(self, audio, **kw):
            calls.append((self.name, kw.get("batch_size")))
            seg = SimpleNamespace(start=0.0, end=1.0, text=" hi ")
            return iter([seg]), SimpleNamespace(language="en", language_probability=0.99)

    monkeypatch.setattr(tr, "get_model", lambda name=None: Fake("plain"))
    monkeypatch.setattr(tr, "get_batched", lambda name=None: Fake("batched"))
    assert tr.transcribe(wav, batch_size=8)[0].text == "hi"
    tr.transcribe(wav, batch_size=0)
    assert calls == [("batched", 8), ("plain", None)]


def test_times_are_plain_numbers_the_database_accepts(monkeypatch, tmp_path):
    """Whisper's word times are numpy numbers. SQLite stores them, PostgreSQL does not."""
    import wave
    from types import SimpleNamespace

    import numpy as np

    from app.pipeline import diarize, transcribe as tr

    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000)
        f.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
    n = np.float64
    word = [SimpleNamespace(start=n(0), end=n(1), word=" Ready?"), SimpleNamespace(start=n(1), end=n(2), word=" Yes.")]
    seg = SimpleNamespace(start=n(0), end=n(2), text=" Ready? Yes.", words=word)
    model = SimpleNamespace(transcribe=lambda audio, **kw: (
        iter([seg]), SimpleNamespace(language="en", language_probability=0.99)))
    monkeypatch.setattr(tr, "get_model", lambda name=None: model)
    segments = tr.transcribe(wav, batch_size=0)
    lines = diarize.label_segments(segments, [diarize.Turn(0, 1, "A"), diarize.Turn(1, 2, "B")]).segments
    assert len(lines) == 2
    for s in segments + lines:
        assert type(s.start) is float and type(s.end) is float


# ---------- speed settings ----------

def test_context_size_fits_the_prompt_in_a_few_fixed_sizes(monkeypatch):
    monkeypatch.setattr(minutes, "OLLAMA_NUM_CTX", 16384)
    assert minutes.context_size("x" * 3000) == 4096
    assert minutes.context_size("x" * 12000) == 8192
    assert minutes.context_size("x" * 30000) == 16384
    assert minutes.context_size("x" * 200000) == 16384  # never above the configured limit


def test_chat_keeps_the_model_loaded_and_caps_the_answer(monkeypatch):
    sent = {}

    class Res:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "{}"}}

    monkeypatch.setattr(minutes, "OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(minutes.requests, "post", lambda url, json, timeout: sent.update(json) or Res())
    minutes._chat("hello")
    assert sent["keep_alive"] == minutes.OLLAMA_KEEP_ALIVE
    assert sent["options"]["num_predict"] == minutes.OLLAMA_NUM_PREDICT
    assert sent["options"]["num_ctx"] == 4096


@needs_ffmpeg
def test_each_stage_is_timed(tmp_path, work_dir, monkeypatch, fake_models, llm, client, auth):
    from .test_api import audio

    def fake_audio(parts, wav):
        wav.parent.mkdir(parents=True, exist_ok=True)
        wav.write_bytes(b"")
        return 22.0

    monkeypatch.setattr(tasks.audio, "prepare_audio", fake_audio)
    fake_transcriber(monkeypatch, TRANSCRIPT)
    mid = int(client.post("/upload", headers=auth, files=audio(), data={"title": "T"}).json()["meeting_id"])
    tasks.process_meeting.apply(args=[mid])
    times = client.get(f"/meetings/{mid}", headers=auth).json()["stage_seconds"]
    assert {"processing", "transcribing", "indexing", "summarising", "verifying"} <= set(times)
    assert all(v >= 0 for v in times.values())


def test_word_error_rate():
    from app.bench import word_error_rate

    assert word_error_rate("Good afternoon, Professor Nelson.", "good afternoon professor nelson") == 0.0
    assert word_error_rate("this is my friend lucy", "this is my friend lacey") == 0.2  # one wrong word
    assert word_error_rate("this is my friend lucy", "this is friend lucy") == 0.2  # one missing
    assert word_error_rate("hello there", "hello hello there") == 0.5  # one extra
    assert word_error_rate("", "") == 0.0
