"""Stage 8: write the minutes and action items with a local LLM (Qwen 2.5 3B through Ollama).

Based on research notebook 05. The model is told to use only the transcript and to leave
owner, deadline and priority empty when the meeting did not state them. Small models still
fill gaps sometimes, so after parsing, an owner or deadline that does not appear anywhere in
the transcript is dropped (the UI then shows "Not stated").

Each statement comes with the [mm:ss] times of the transcript lines it is based on, so the
verify stage can check it against the right part of the meeting rather than relying on search
alone. A made-up statement still fails there: the cited lines do not back it up.

Long meetings are split into windows that each fit the model's context; the partial minutes
are then joined.
"""

import json
import logging
import os
import re
from dataclasses import dataclass, field

import requests

from . import PipelineError
from .indexing import SegmentRow

log = logging.getLogger(__name__)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "").strip().rstrip("/")  # empty = stage is off
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
OLLAMA_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "16384"))  # the most the model may read at once
# Keep the model in memory between meetings. Ollama's default (5 minutes) means most meetings
# pay the loading time again.
OLLAMA_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "30m")
# Upper limit on the answer's length, so a model that starts rambling cannot run for minutes.
OLLAMA_NUM_PREDICT = int(os.environ.get("OLLAMA_NUM_PREDICT", "2048"))
OLLAMA_TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "900"))  # seconds per request
# About 4 characters per token: 36k characters leaves room for the prompt and the answer.
WINDOW_CHARS = int(os.environ.get("MINUTES_WINDOW_CHARS", "36000"))

PRIORITIES = {"HIGH", "MEDIUM", "LOW"}
NOT_STATED = {"", "not stated", "none", "null", "n/a", "na", "unknown", "unspecified", "tbd", "-"}
# A priority is only kept if the meeting talked about urgency at all.
PRIORITY_WORDS = re.compile(r"\b(priority|urgent|urgently|asap|important|critical|high|low)\b", re.I)
STOPWORDS = {
    "the", "a", "an", "of", "on", "in", "by", "at", "to", "and", "or", "for", "end", "next",
    "this", "that", "before", "after", "within", "until", "week", "day", "days", "weeks",
}


@dataclass
class Point:
    """One statement in the minutes, with the transcript times (seconds) the model says it
    came from. The verify stage checks the statement against the transcript around them."""

    text: str
    times: list[float] = field(default_factory=list)


@dataclass
class DiscussionPoint:
    topic: str
    summary: str
    times: list[float] = field(default_factory=list)


@dataclass
class ActionItem:
    task: str
    owner: str | None = None
    deadline: str | None = None
    priority: str | None = None
    times: list[float] = field(default_factory=list)


@dataclass
class Minutes:
    summary: list[Point] = field(default_factory=list)  # short sentences, one fact each
    discussion_points: list[DiscussionPoint] = field(default_factory=list)
    decisions: list[Point] = field(default_factory=list)
    open_questions: list[Point] = field(default_factory=list)
    action_items: list[ActionItem] = field(default_factory=list)

    @property
    def executive_summary(self) -> str:
        return " ".join(p.text for p in self.summary)


def enabled() -> bool:
    return bool(OLLAMA_URL)


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

# The maxItems limits stop a small model from listing forever: an answer that reaches
# OLLAMA_NUM_PREDICT is cut off in the middle of the JSON and cannot be read.
_TIMES = {"type": "array", "items": {"type": "string"}, "maxItems": 3}
_POINT = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "times": _TIMES},
    "required": ["text", "times"],
}
SCHEMA = {
    "type": "object",
    "properties": {
        "executive_summary": {"type": "array", "items": _POINT, "maxItems": 5},
        "discussion_points": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {"topic": {"type": "string"}, "summary": {"type": "string"}, "times": _TIMES},
                "required": ["topic", "summary", "times"],
            },
        },
        "decisions": {"type": "array", "items": _POINT, "maxItems": 8},
        "open_questions": {"type": "array", "items": _POINT, "maxItems": 6},
        "action_items": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "owner": {"type": ["string", "null"]},
                    "deadline": {"type": ["string", "null"]},
                    "priority": {"type": ["string", "null"]},
                    "times": _TIMES,
                },
                "required": ["task", "owner", "deadline", "priority", "times"],
            },
        },
    },
    "required": ["executive_summary", "discussion_points", "decisions", "open_questions", "action_items"],
}

PROMPT = """You are Verity, an assistant that writes meeting minutes.

Write the minutes using ONLY the transcript below. Each line starts with its time [mm:ss].

Rules:
1. Do not invent information or fill in missing details.
2. A suggestion, invitation or question is not a decision. Only list decisions the speakers
   clearly agreed on.
3. Only list an action item when someone explicitly takes on or is given a task.
4. If the owner, deadline or priority of an action item is not said in the transcript, use null.
   Priority, when stated, is one of HIGH, MEDIUM, LOW.
5. Write every statement as ONE short sentence with ONE fact. Split "A, and B" into two sentences.
6. For every statement, list in "times" the [mm:ss] times of the transcript lines it is based on.
7. Keep the speakers' meaning. Use speaker labels or names only as they appear.
8. Write what was said, asked or decided, not descriptions of the meeting itself.
   Wrong: "The meeting covered the budget." Right: "Sara said the budget rose by 10%."
9. The owner of an action item is the person who will DO the task, not the person who asked
   for it. If nobody accepted the task, the owner is null.
10. Cover the whole transcript, from the first line to the last, not only the end.
{part_note}
TRANSCRIPT:
{transcript}

Return JSON with:
- executive_summary: 2-5 short statements, each {{text, times}}
- discussion_points: list of {{topic, summary, times}}
- decisions: list of {{text, times}}
- open_questions: list of {{text, times}}
- action_items: list of {{task, owner, deadline, priority, times}}
Use empty lists when there is nothing to report."""

# Added to the end of the prompt for the second try, so Ollama can reuse its reading of the rest.
RETRY_NOTE = """

Your last answer could not be used. Keep this one short: only the most important points, at most
4 per list and at most 2 times per statement."""


def _timestamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


def transcript_lines(segments: list[SegmentRow]) -> list[str]:
    return [f"[{_timestamp(s.start)}] {s.line()}" for s in segments]


def windows(lines: list[str], max_chars: int = 0) -> list[str]:
    max_chars = max_chars or WINDOW_CHARS
    out: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) + 1 > max_chars:
            out.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        out.append("\n".join(current))
    return out


# ---------------------------------------------------------------------------
# Talking to Ollama
# ---------------------------------------------------------------------------


def ensure_model() -> None:
    """Downloads the model into Ollama the first time (about 2 GB for qwen2.5:3b)."""
    try:
        tags = requests.get(f"{OLLAMA_URL}/api/tags", timeout=30).json()
    except requests.RequestException as exc:
        raise PipelineError(f"Could not reach the minutes model service (Ollama): {exc}") from exc
    names = {m.get("name") for m in tags.get("models", [])} | {m.get("model") for m in tags.get("models", [])}
    if OLLAMA_MODEL in names or f"{OLLAMA_MODEL}:latest" in names:
        return
    log.info("pulling %s into ollama (first run only)", OLLAMA_MODEL)
    try:
        r = requests.post(f"{OLLAMA_URL}/api/pull", json={"model": OLLAMA_MODEL, "stream": False}, timeout=3600)
        r.raise_for_status()
    except requests.RequestException as exc:
        raise PipelineError(f"Could not download the minutes model {OLLAMA_MODEL}: {exc}") from exc


def context_size(prompt: str) -> int:
    """Smallest of 4k / 8k / 16k tokens that fits the prompt plus the answer. A smaller
    context uses less memory and starts faster on low-end machines. Only these few sizes
    are used, because Ollama reloads the model whenever the size changes."""
    needed = len(prompt) // 3 + OLLAMA_NUM_PREDICT  # ~3 characters per token, on the safe side
    for size in (4096, 8192, 16384, 32768):
        if needed <= size:
            return min(size, OLLAMA_NUM_CTX)
    return OLLAMA_NUM_CTX


def _chat(prompt: str) -> str:
    try:
        r = requests.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": OLLAMA_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "format": SCHEMA,
                "stream": False,
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {
                    "temperature": 0.1,
                    "num_ctx": context_size(prompt),
                    "num_predict": OLLAMA_NUM_PREDICT,
                },
            },
            timeout=OLLAMA_TIMEOUT,
        )
        r.raise_for_status()
    except requests.RequestException as exc:
        raise PipelineError(f"The minutes model (Ollama) did not answer: {exc}") from exc
    data = r.json()
    log.info(
        "ollama: read %s tokens, wrote %s tokens in %.0fs, stopped because: %s",
        data.get("prompt_eval_count"), data.get("eval_count"),
        (data.get("total_duration") or 0) / 1e9, data.get("done_reason"),
    )
    if data.get("done_reason") == "length":
        raise PipelineError("The minutes model's answer was too long and got cut off")
    return data.get("message", {}).get("content", "")


# ---------------------------------------------------------------------------
# Cleaning the answer
# ---------------------------------------------------------------------------


def _text(value) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _optional(value) -> str | None:
    t = _text(value)
    return None if t.lower().strip(".") in NOT_STATED else t


def _times(value) -> list[float]:
    """["01:05", "2:30", 65] -> [65.0, 150.0]. Anything unreadable is skipped."""
    if not isinstance(value, list):
        value = [value] if value not in (None, "") else []
    out = []
    for v in value:
        if isinstance(v, (int, float)):
            out.append(float(v))
            continue
        m = re.search(r"(?:(\d+):)?(\d{1,2}):(\d{2})", str(v))
        if m:
            h, mm, ss = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
            out.append(float(h * 3600 + mm * 60 + ss))
    return out


def _points(value) -> list[Point]:
    """Accepts a list of {text, times}, a list of strings, or one paragraph string."""
    if isinstance(value, str):
        from .verify import split_sentences  # a model that ignored the schema

        return [Point(t) for t in split_sentences(value)]
    if not isinstance(value, list):
        return []
    out = []
    for v in value:
        if isinstance(v, dict):
            t = _text(v.get("text") or v.get("summary") or v.get("statement") or "")
            times = _times(v.get("times"))
        else:
            t, times = _text(v), []
        if t and t.lower().strip(".") not in NOT_STATED:
            out.append(Point(t, times))
    return out


def parse_minutes(raw: str) -> Minutes:
    """Turns the model's answer into Minutes. Tolerates code fences, missing keys, plain
    strings instead of objects, and "Not stated" placeholders. Raises PipelineError if it
    is not JSON at all."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        try:
            data = json.loads(match.group(0)) if match else None
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict):
        raise PipelineError("The minutes model returned an answer that could not be read")

    points = []
    for p in data.get("discussion_points") or []:
        if isinstance(p, dict):
            topic, text = _text(p.get("topic")), _text(p.get("summary"))
            if topic or text:
                points.append(DiscussionPoint(topic or "Discussion", text, _times(p.get("times"))))
        elif _text(p):
            points.append(DiscussionPoint("Discussion", _text(p)))

    items = []
    for a in data.get("action_items") or []:
        if not isinstance(a, dict) or not _text(a.get("task")):
            continue
        priority = (_optional(a.get("priority")) or "").upper()
        items.append(
            ActionItem(
                task=_text(a.get("task")),
                owner=_optional(a.get("owner")),
                deadline=_optional(a.get("deadline")),
                priority=priority if priority in PRIORITIES else None,
                times=_times(a.get("times")),
            )
        )
    return Minutes(
        summary=_points(data.get("executive_summary", data.get("meeting_summary", []))),
        discussion_points=points,
        decisions=_points(data.get("decisions")),
        open_questions=_points(data.get("open_questions")),
        action_items=items,
    )


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def ground_action_items(minutes: Minutes, segments: list[SegmentRow]) -> Minutes:
    """Never guess owners and deadlines: keep them only if the transcript backs them up."""
    transcript_words = set(_words(" ".join(s.text for s in segments)))
    speakers = {(s.speaker or "").lower() for s in segments if s.speaker}
    talks_priority = any(PRIORITY_WORDS.search(s.text) for s in segments)

    for item in minutes.action_items:
        if item.owner and item.owner.lower() not in speakers:
            name_words = [w for w in _words(item.owner) if len(w) >= 3]
            if not name_words or not any(w in transcript_words for w in name_words):
                log.info("dropping owner %r: not in the transcript", item.owner)
                item.owner = None
        if item.deadline:
            key = [w for w in _words(item.deadline) if w not in STOPWORDS]
            if key and not all(w in transcript_words for w in key):
                log.info("dropping deadline %r: not in the transcript", item.deadline)
                item.deadline = None
        if item.priority and not talks_priority:
            item.priority = None
    return minutes


def _merge(parts: list[Minutes]) -> Minutes:
    if len(parts) == 1:
        return parts[0]

    def unique(values, key):
        seen, out = set(), []
        for v in values:
            k = key(v).lower()
            if k not in seen:
                seen.add(k)
                out.append(v)
        return out

    return Minutes(
        summary=unique([p for m in parts for p in m.summary], lambda p: p.text),
        discussion_points=unique([d for m in parts for d in m.discussion_points], lambda d: d.topic + d.summary),
        decisions=unique([d for m in parts for d in m.decisions], lambda p: p.text),
        open_questions=unique([q for m in parts for q in m.open_questions], lambda p: p.text),
        action_items=unique([a for m in parts for a in m.action_items], lambda a: a.task),
    )


def generate_minutes(segments: list[SegmentRow]) -> Minutes:
    """The whole stage."""
    ensure_model()
    parts = windows(transcript_lines(segments))
    results = []
    for i, text in enumerate(parts):
        note = "" if len(parts) == 1 else f"\nThis is part {i + 1} of {len(parts)} of a longer meeting.\n"
        prompt = PROMPT.format(part_note=note, transcript=text)
        try:
            results.append(parse_minutes(_chat(prompt)))
        except PipelineError as exc:
            log.warning("no usable minutes for part %d (%s), asking once more", i + 1, exc)
            results.append(parse_minutes(_chat(prompt + RETRY_NOTE)))
    return ground_action_items(_merge(results), segments)
