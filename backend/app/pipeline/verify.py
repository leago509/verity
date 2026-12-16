"""Stage 9: check every statement in the minutes against the transcript.

Based on research notebook 06. For each claim:
  1. collect places in the transcript to check it against: the times the minutes cited for it
     (stage 8) and the closest chunks from the index (stage 7);
  2. widen each place to a window of about 40 seconds of conversation, with speaker labels,
     because a single line ("Please stop by my office") often only makes sense with the lines
     around it;
  3. run the NLI model (cross-encoder/nli-deberta-v3-base) with each window as the premise and
     the claim as the hypothesis;
  4. label the claim with the rule in classify(): SUPPORTED needs the cited lines themselves
     (plus one line either side) to back it; support found only in the wider window is
     PARTIALLY_SUPPORTED. Compound statements are split and the weakest part decides.

The notebook labelled claims by hand at the end. Here the label comes from fixed thresholds
so the pipeline runs on its own. The thresholds are settings, so they can be tuned once the
labelled meetings (pipeline step 12) show where they go wrong.
"""

import logging
import os
import re
from dataclasses import dataclass, field

from .indexing import Hit, SegmentRow, embed

log = logging.getLogger(__name__)

NLI_MODEL = os.environ.get("NLI_MODEL", "cross-encoder/nli-deberta-v3-base")
TOP_K = int(os.environ.get("VERIFY_TOP_K", "4"))
SUPPORTED_AT = float(os.environ.get("VERIFY_SUPPORTED_AT", "0.7"))  # entailment needed for SUPPORTED
PARTIAL_AT = float(os.environ.get("VERIFY_PARTIAL_AT", "0.3"))  # entailment needed for PARTIALLY_SUPPORTED
CONTRADICTION_AT = float(os.environ.get("VERIFY_CONTRADICTION_AT", "0.7"))
MIN_SIMILARITY = float(os.environ.get("VERIFY_MIN_SIMILARITY", "0.25"))  # below this a chunk is not evidence
MAX_EVIDENCE = int(os.environ.get("VERIFY_MAX_EVIDENCE", "5"))  # evidence segments listed per claim
WINDOW_BEFORE = float(os.environ.get("VERIFY_WINDOW_BEFORE", "15"))  # seconds of context before a spot
WINDOW_AFTER = float(os.environ.get("VERIFY_WINDOW_AFTER", "25"))  # and after it
MAX_PREMISE_CHARS = int(os.environ.get("VERIFY_MAX_PREMISE_CHARS", "1500"))  # NLI reads ~512 tokens
MAX_WINDOWS = int(os.environ.get("VERIFY_MAX_WINDOWS", "6"))


@dataclass
class Verdict:
    classification: str  # supported | partially_supported | unsupported
    nli_label: str  # ENTAILMENT | NEUTRAL | CONTRADICTION
    score: float  # best entailment probability, 0..1
    # (segment_id, similarity, entailment), best match first
    evidence: list[tuple[int, float, float]] = field(default_factory=list)


def split_sentences(text: str) -> list[str]:
    """Splits a paragraph into sentences, so each can be checked on its own."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", (text or "").strip())
    return [p.strip() for p in parts if len(p.strip()) > 3]


def classify(
    close: float, wide: float, close_contradiction: float, has_evidence: bool
) -> tuple[str, str]:
    """The labelling rule.

    close: best entailment from the lines the statement points to (plus one line either side)
    wide:  best entailment from the ~40-second windows around them
    close_contradiction: strongest contradiction from those close lines

    SUPPORTED needs the close lines to back the statement. A wide window holds many names
    and facts, and the NLI model can combine them wrongly ("Jennifer invited Lucy" when it was
    Professor Nelson), so support found only there counts as partial."""
    if not has_evidence:
        return "unsupported", "NEUTRAL"
    if close >= SUPPORTED_AT:
        return "supported", "ENTAILMENT"
    if close_contradiction >= CONTRADICTION_AT and close < PARTIAL_AT:
        return "unsupported", "CONTRADICTION"
    if max(close, wide) >= PARTIAL_AT:
        return "partially_supported", "NEUTRAL"
    return "unsupported", "NEUTRAL"


RANK = {"unsupported": 0, "partially_supported": 1, "supported": 2}

# "The meeting covered X, Y and Z" lists topics rather than stating a fact, and no short
# stretch of transcript can entail it, so it is shown but not checked. Statements of fact
# about the meeting ("The meeting ended with Peter leaving") are still checked.
_OVERVIEW = re.compile(
    r"^(the|this|today's)\s+(meeting|discussion|call|conversation|session)\s+"
    r"(covered|discussed|included|focused on|touched on|was about|addressed|centred on|centered on|revolved around)\b",
    re.I,
)


def is_overview(text: str) -> bool:
    return bool(_OVERVIEW.match(text.strip()))


def split_claim(text: str) -> list[str]:
    """Splits a compound statement ("A, and B" / "A; B") into parts that are checked one by
    one. A statement is only as supported as its weakest part. Parts shorter than four words
    stay attached, so lists like "paper, and ink" are not cut up."""
    parts = [p.strip(" ,;.") for p in re.split(r",\s+and\s+|;\s+|,\s+but\s+", text.strip())]
    out: list[str] = []
    for p in parts:
        if out and len(p.split()) < 4:
            out[-1] = f"{out[-1]} and {p}"
        elif p:
            out.append(p)
    if len(out) > 1 and len(out[0].split()) < 4:
        out[1] = f"{out[0]} and {out[1]}"
        out = out[1:]
    return [p if p.endswith((".", "!", "?")) else p + "." for p in out] or [text]


_nli = None


def get_nli():
    global _nli
    if _nli is None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        from .cpu import configure_torch

        configure_torch()
        log.info("loading NLI model %s", NLI_MODEL)
        tokenizer = AutoTokenizer.from_pretrained(NLI_MODEL)
        model = AutoModelForSequenceClassification.from_pretrained(NLI_MODEL).eval()
        labels = {i: name.lower() for i, name in model.config.id2label.items()}
        _nli = (torch, tokenizer, model, labels)
    return _nli


def nli_scores(pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
    """(premise, hypothesis) -> {"entailment": p, "neutral": p, "contradiction": p}"""
    if not pairs:
        return []
    torch, tokenizer, model, labels = get_nli()
    out: list[dict[str, float]] = []
    for i in range(0, len(pairs), 16):
        batch = pairs[i : i + 16]
        inputs = tokenizer(
            [p for p, _ in batch], [h for _, h in batch],
            return_tensors="pt", padding=True, truncation="only_first", max_length=512,
        )
        with torch.inference_mode():
            probs = torch.softmax(model(**inputs).logits, dim=1)
        for row in probs:
            out.append({labels[j]: float(row[j]) for j in range(len(row))})
    return out


def _window(segments: list[SegmentRow], start: float, end: float) -> list[SegmentRow]:
    """The segments from WINDOW_BEFORE seconds before `start` to WINDOW_AFTER after `end`,
    trimmed from the outside in until the text fits the NLI model."""
    win = [s for s in segments if s.end >= start - WINDOW_BEFORE and s.start <= end + WINDOW_AFTER]
    centre = (start + end) / 2
    while len(win) > 1 and sum(len(s.line()) + 1 for s in win) > MAX_PREMISE_CHARS:
        far = max(win, key=lambda s: abs((s.start + s.end) / 2 - centre))
        win.remove(far)
    return win


def _close(segments: list[SegmentRow], start: float, end: float) -> list[SegmentRow]:
    """The lines at a spot plus one line either side."""
    if not segments:
        return []
    hit = [i for i, s in enumerate(segments) if s.end > start and s.start <= end]
    if not hit:  # a time between lines: take the nearest line
        mid = (start + end) / 2
        hit = [min(range(len(segments)), key=lambda i: abs(segments[i].start - mid))]
    return segments[max(0, hit[0] - 1) : hit[-1] + 2]


def _premise(rows: list[SegmentRow]) -> str:
    return "\n".join(s.line() for s in rows)


def verify_claim(claim: str, index, times: list[float] | None = None) -> Verdict:
    """Checks one statement. `times` are the transcript times the minutes cited for it.
    A compound statement is split and each part checked; the weakest part decides."""
    parts = split_claim(claim)
    if len(parts) == 1:
        return _verify_one(claim, index, times)
    verdicts = [_verify_one(p, index, times) for p in parts]
    worst = min(verdicts, key=lambda v: (RANK[v.classification], v.score))
    evidence, seen = [], set()
    for v in verdicts:
        for e in v.evidence:
            if e[0] not in seen:
                seen.add(e[0])
                evidence.append(e)
    return Verdict(worst.classification, worst.nli_label, worst.score, evidence[:MAX_EVIDENCE])


def _verify_one(claim: str, index, times: list[float] | None) -> Verdict:
    segments: list[SegmentRow] = getattr(index, "segments", [])
    by_id = {s.id: s for s in segments}
    vector = embed([claim])[0]

    # Places to look: cited times first, then search results
    spots: list[tuple[float, float]] = [(t, t) for t in sorted(set(times or []))[:3]]
    for h in index.query(vector, TOP_K):
        if h.similarity < MIN_SIMILARITY:
            continue
        rows = [by_id[i] for i in h.chunk.segment_ids if i in by_id]
        if rows:
            spots.append((rows[0].start, rows[-1].end))

    close_wins: list[list[SegmentRow]] = []
    wide_wins: list[list[SegmentRow]] = []
    seen: set[tuple[int, ...]] = set()
    for start, end in spots[:MAX_WINDOWS]:
        for win, bucket in ((_close(segments, start, end), close_wins), (_window(segments, start, end), wide_wins)):
            key = tuple(s.id for s in win)
            if win and key not in seen:
                seen.add(key)
                bucket.append(win)
    if not close_wins and not wide_wins:
        return Verdict("unsupported", "NEUTRAL", 0.0, [])

    scores = nli_scores([(_premise(w), claim) for w in close_wins + wide_wins])
    close_s, wide_s = scores[: len(close_wins)], scores[len(close_wins) :]
    close = max((s.get("entailment", 0.0) for s in close_s), default=0.0)
    wide = max((s.get("entailment", 0.0) for s in wide_s), default=0.0)
    contra = max((s.get("contradiction", 0.0) for s in close_s), default=0.0)
    classification, label = classify(close, wide, contra, True)
    score = close if classification == "supported" else max(close, wide)

    # Evidence: the lines in the best-scoring window that match the claim on their own
    wins, all_s = close_wins + wide_wins, close_s + wide_s
    best = max(range(len(wins)), key=lambda i: (all_s[i].get("entailment", 0.0), -len(wins[i])))
    sims = index.segment_similarity(vector, [s.id for s in wins[best]])
    chosen = sorted(((i, sim) for i, sim in sims.items() if sim >= MIN_SIMILARITY), key=lambda kv: -kv[1])
    if not chosen and sims:
        top = max(sims, key=sims.get)
        chosen = [(top, sims[top])]
    win_entail = all_s[best].get("entailment", 0.0)
    return Verdict(
        classification,
        label,
        round(score, 4),
        [(seg_id, round(sim, 4), round(win_entail, 4)) for seg_id, sim in chosen[:MAX_EVIDENCE]],
    )
