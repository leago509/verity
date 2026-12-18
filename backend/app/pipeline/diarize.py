"""Stage 3: work out who is speaking when (speaker diarization) with pyannote.

This stage is optional. Without an HF_TOKEN, or if anything in it goes wrong, the meeting
still finishes with an unlabelled transcript. Speakers come out as "Speaker 1", "Speaker 2"
in the order they first talk. Matching them to real names is a separate, later step.
"""

import logging
import os
from dataclasses import dataclass, replace
from pathlib import Path

from .fingerprints import share_windows
from .transcribe import Segment, Word, load_wav

log = logging.getLogger(__name__)

HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()
DIARIZE_MODEL = os.environ.get("DIARIZE_MODEL", "pyannote/speaker-diarization-community-1")
# Optional hints; leave empty to let the model decide how many people spoke.
MIN_SPEAKERS = int(os.environ.get("DIARIZE_MIN_SPEAKERS", "0") or 0)
MAX_SPEAKERS = int(os.environ.get("DIARIZE_MAX_SPEAKERS", "0") or 0)
SAMPLE_RATE = 16000
# Speed settings. Neither batch size changes the result. Finding speaker turns is fastest in big
# batches; voice fingerprints are fastest in small ones on a CPU, in multiples of 3 so that a
# window's three people stay together (see fingerprints.py).
BATCH_SIZE = int(os.environ.get("DIARIZE_BATCH_SIZE", "32") or 1)
EMBED_BATCH_SIZE = int(os.environ.get("DIARIZE_EMBED_BATCH_SIZE", "6") or 1)
# How far the 10 s window moves each time (0.1 = 1 s). A larger step does less work but can blur
# where one speaker stops and the next starts; app/bench.py measures it.
STEP = float(os.environ.get("DIARIZE_STEP", "0.1") or 0.1)
# A word this close (seconds) to a speaker's turn still belongs to it, because word times and
# turn edges are both slightly off. Further away than this, the speaker is unknown.
MAX_GAP = 1.0
# One speaker's turn inside another's that is shorter than this is treated as a wobble of the
# model, not as someone talking. A quick "yes" takes about 0.3 s.
MIN_TURN = 0.2

NOTICE_OFF = "Speaker detection is turned off on this server, so the transcript does not show who spoke."
NOTICE_FAILED = "Speaker detection did not work for this recording, so the transcript does not show who spoke."
NOTICE_NONE = "No separate speakers could be detected in this recording."


@dataclass
class Turn:
    start: float
    end: float
    speaker: str  # the model's own label, e.g. SPEAKER_00


@dataclass
class Labelled:
    """The transcript cut at speaker changes, with one speaker per line (None = unknown)."""

    segments: list[Segment]
    speakers: list[str | None]
    notice: str | None = None  # why there are no speakers, in words for the user


def enabled() -> bool:
    return bool(HF_TOKEN)


_pipeline = None


def get_pipeline():
    """Loads the model once per worker process. The first call downloads it into the
    Hugging Face cache (kept on the models volume), so later runs are fast."""
    global _pipeline
    if _pipeline is None:
        from pyannote.audio import Pipeline  # imported here: only the worker has it

        from .cpu import configure_torch

        configure_torch()
        log.info("loading diarization model %s", DIARIZE_MODEL)
        _pipeline = Pipeline.from_pretrained(DIARIZE_MODEL, token=HF_TOKEN)
        tune(_pipeline, BATCH_SIZE, STEP)
        model = getattr(getattr(_pipeline, "_embedding", None), "model_", None)
        if model is not None:
            share_windows(model)
    return _pipeline


def tune(pipeline, batch_size: int, step: float, embed_batch_size: int | None = None) -> None:
    """Applies the speed settings to a loaded pipeline. They are plain attributes, so they
    can be changed between runs (the benchmark does this)."""
    pipeline.segmentation_batch_size = batch_size
    pipeline.embedding_batch_size = embed_batch_size or EMBED_BATCH_SIZE
    seg = pipeline._segmentation
    pipeline.segmentation_step = step
    seg.step = step * seg.duration
    log.info(
        "diarization: batch sizes %d and %d, window step %.0f%% (%.1f s)",
        batch_size, pipeline.embedding_batch_size, step * 100, seg.step,
    )


def diarize(wav: Path, pipeline=None) -> list[Turn]:
    import torch

    # Hand over the audio already loaded, so pyannote never has to decode a file itself
    waveform = torch.from_numpy(load_wav(wav)).unsqueeze(0)  # shape (channels=1, samples)
    kwargs = {}
    if MIN_SPEAKERS:
        kwargs["min_speakers"] = MIN_SPEAKERS
    if MAX_SPEAKERS:
        kwargs["max_speakers"] = MAX_SPEAKERS
    output = (pipeline or get_pipeline())({"waveform": waveform, "sample_rate": SAMPLE_RATE}, **kwargs)
    # Newer versions return an object; the "exclusive" view has no overlapping speech, which
    # makes it the easiest to line up with transcript segments. Older ones return it directly.
    annotation = getattr(output, "exclusive_speaker_diarization", None) or getattr(
        output, "speaker_diarization", output
    )
    return [Turn(t.start, t.end, label) for t, _, label in annotation.itertracks(yield_label=True)]


def speaker_at(start: float, end: float, turns: list[Turn]) -> str | None:
    """Who talks the most between two times. If nobody does, the nearest turn within MAX_GAP;
    beyond that nobody, rather than a guess."""
    overlap: dict[str, float] = {}
    for t in turns:
        o = min(end, t.end) - max(start, t.start)
        if o > 0:
            overlap[t.speaker] = overlap.get(t.speaker, 0.0) + o
    if overlap:
        return max(overlap, key=overlap.get)

    def gap(t: Turn) -> float:
        return max(t.start - end, start - t.end, 0.0)

    nearest = min(turns, key=gap, default=None)
    return nearest.speaker if nearest is not None and gap(nearest) <= MAX_GAP else None


def steady_turns(turns: list[Turn]) -> list[Turn]:
    """Drops wobbles: a turn shorter than MIN_TURN with the same other person right before and
    after it."""
    turns = sorted(turns, key=lambda t: t.start)
    out: list[Turn] = []
    for i, t in enumerate(turns):
        before = turns[i - 1] if i else None
        after = turns[i + 1] if i + 1 < len(turns) else None
        if (
            t.end - t.start < MIN_TURN
            and before is not None
            and after is not None
            and before.speaker == after.speaker != t.speaker
            and t.start - before.end < MIN_TURN
            and after.start - t.end < MIN_TURN
        ):
            continue
        out.append(t)
    return out


def split_segment(seg: Segment, turns: list[Turn]) -> list[tuple[Segment, str | None]]:
    """Cuts one transcript segment wherever the speaker changes, using the time of each word.
    Without word times it cannot be cut, so it goes to whoever talks the most during it."""
    if not seg.words:
        return [(seg, speaker_at(seg.start, seg.end, turns))]

    # Whisper starts each word with a space, except in languages written without spaces
    spaced = sum(w.text.startswith(" ") for w in seg.words) > len(seg.words) / 2
    runs: list[tuple[str | None, list[Word]]] = []
    for w in seg.words:
        who = speaker_at(w.start, w.end, turns)
        # " half" + "-hour" is one spoken word in two pieces: never cut inside it
        if runs and (runs[-1][0] == who or (spaced and not w.text.startswith(" "))):
            runs[-1][1].append(w)
        else:
            runs.append((who, [w]))
    if len(runs) == 1:
        return [(seg, runs[0][0])]
    lines = []
    for who, words in runs:
        text = "".join(w.text for w in words).strip()
        if text:
            part = replace(seg, start=round(words[0].start, 2), end=round(words[-1].end, 2), text=text, words=words)
            lines.append((part, who))
    return lines


def label_segments(segments: list[Segment], turns: list[Turn]) -> Labelled:
    """One speaker per line, named "Speaker 1", "Speaker 2"... in order of first appearance, so
    two voices never share a name. Segments with several speakers become several lines."""
    if not turns:
        return Labelled(segments, [None] * len(segments), NOTICE_NONE)
    turns = steady_turns(turns)
    lines = [line for seg in segments for line in split_segment(seg, turns)]
    names: dict[str, str] = {}
    for _, who in lines:
        if who is not None:
            names.setdefault(who, f"Speaker {len(names) + 1}")
    return Labelled([s for s, _ in lines], [names[who] if who is not None else None for _, who in lines])


def label_speakers(wav: Path, segments: list[Segment]) -> Labelled:
    """The whole stage. When it is off or fails, the transcript comes back unchanged with a
    notice for the user; the technical reason goes to the log."""
    if not enabled():
        log.info("HF_TOKEN not set, skipping speaker labels")
        return Labelled(segments, [None] * len(segments), NOTICE_OFF)
    try:
        result = label_segments(segments, diarize(wav))
    except Exception:
        log.exception("speaker labelling failed, continuing without speaker labels")
        return Labelled(segments, [None] * len(segments), NOTICE_FAILED)
    log.info(
        "found %d speaker(s); %d transcript blocks became %d lines, %d with an unknown speaker",
        len({s for s in result.speakers if s}), len(segments), len(result.segments), result.speakers.count(None),
    )
    return result
