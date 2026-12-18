"""Transcript clean-up: removes known Whisper mistakes before anything else reads the text.

Whisper was trained on a lot of subtitled video, and it has three well-known failure modes
that hurt meeting transcripts:

1. Made-up text over silence or noise. With nothing to hear, it writes phrases from its
   training data ("Thank you for watching", "Please subscribe", "Subtitles by ...").
2. Repetition loops. It gets stuck and writes the same phrase many times in one segment.
3. Duplicated segments. The same sentence comes out twice in a row.

Whisper reports, for every segment, how sure it is that there was speech (no_speech_prob),
how confident it is in the words (avg_logprob) and how repetitive the text is
(compression_ratio). This module uses those numbers, so real speech that happens to look
like a hallucination ("thank you" said in a meeting, at normal confidence) is kept.

The thresholds follow the ones OpenAI's Whisper uses internally to decide that a piece of
audio is silence (no_speech 0.6 together with logprob -1.0) or a failed decode (compression
ratio 2.4).
"""

import logging
import re
from dataclasses import dataclass, replace

log = logging.getLogger(__name__)

NO_SPEECH = 0.6  # Whisper's own no_speech_threshold
LOW_LOGPROB = -1.0  # Whisper's own logprob_threshold
LOOPING = 2.4  # Whisper's own compression_ratio_threshold
DUPLICATE_GAP = 2.0  # seconds: identical text this close to the previous segment is a repeat

# Phrases Whisper invents over silence, from subtitle credits and video sign-offs.
STOCK_PHRASES = re.compile(
    r"^(thank you( very much)?( for watching| for listening)?|thanks for watching|"
    r"please subscribe.*|subscribe to .*|like and subscribe.*|subtitles? by .*|"
    r"captions? by .*|transcribed by .*|amara\.org.*|www\.\S+|you)[.!]*$",
    re.I,
)


@dataclass
class Stats:
    silence: int = 0  # dropped: made up over silence
    stock: int = 0  # dropped: low-confidence stock phrase
    loops: int = 0  # shortened: repetition loop collapsed
    duplicates: int = 0  # dropped: same text as the segment before

    def total(self) -> int:
        return self.silence + self.stock + self.loops + self.duplicates


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def _without_repeats(words: list[str], min_repeats: int = 3) -> list[int]:
    """The positions of the words that stay once repetition loops are removed."""
    words = list(words)
    kept = list(range(len(words)))
    changed = True
    while changed:
        changed = False
        for size in range(1, 9):
            i = 0
            while i + size * min_repeats <= len(words):
                unit = [_norm(w) for w in words[i : i + size]]
                n = 1
                while words[i + n * size : i + (n + 1) * size] and [
                    _norm(w) for w in words[i + n * size : i + (n + 1) * size]
                ] == unit:
                    n += 1
                if n >= min_repeats and any(unit):
                    del words[i + size : i + n * size]
                    del kept[i + size : i + n * size]
                    changed = True
                i += 1
    return kept


def collapse_repeats(text: str, min_repeats: int = 3) -> str:
    """'we will we will we will we will go' -> 'we will go'. A phrase of 1-8 words said
    `min_repeats` or more times in a row is kept once. Shorter runs ("no, no") stay."""
    words = text.split()
    return " ".join(words[i] for i in _without_repeats(words, min_repeats))


def _collapse_words(segment):
    """The same clean-up for the segment's timed words, so they keep matching its text. If the
    two cannot be lined up, the word times are dropped rather than left wrong."""
    timed = getattr(segment, "words", None)
    if not timed:
        return None
    written = segment.text.split()
    if len(timed) != len(written):
        return None
    return [timed[i] for i in _without_repeats(written)]


def clean(segments: list, stats: Stats | None = None) -> list:
    """Returns the segments with the mistakes above removed. Segments without confidence
    numbers (from tests or other sources) are only checked for loops and duplicates."""
    stats = stats if stats is not None else Stats()
    out: list = []
    for s in segments:
        no_speech = getattr(s, "no_speech_prob", None)
        logprob = getattr(s, "avg_logprob", None)
        ratio = getattr(s, "compression_ratio", None)

        if no_speech is not None and logprob is not None and no_speech > NO_SPEECH and logprob < LOW_LOGPROB:
            stats.silence += 1
            continue
        if STOCK_PHRASES.match(s.text.strip()) and (
            (logprob is not None and logprob < -0.5) or (no_speech is not None and no_speech > 0.3)
        ):
            stats.stock += 1
            continue

        text = s.text
        if ratio is None or ratio > LOOPING or len(text.split()) >= 9:
            shorter = collapse_repeats(text)
            if shorter != text:
                stats.loops += 1
                s = replace(s, text=shorter, words=_collapse_words(s)) if hasattr(s, "words") else replace(s, text=shorter)

        prev = out[-1] if out else None
        if prev is not None and _norm(prev.text) == _norm(s.text) and s.start - prev.end <= DUPLICATE_GAP:
            stats.duplicates += 1
            out[-1] = replace(prev, end=max(prev.end, s.end))
            continue
        out.append(s)

    if stats.total():
        log.info(
            "transcript clean-up: %d silence, %d stock phrases, %d loops, %d duplicates",
            stats.silence, stats.stock, stats.loops, stats.duplicates,
        )
    return out
