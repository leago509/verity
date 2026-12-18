"""Stage 3: work out who is speaking when (speaker diarization) with pyannote.

This stage is optional. Without an HF_TOKEN, or if anything in it goes wrong, the meeting
still finishes with an unlabelled transcript. Speakers come out as "Speaker 1", "Speaker 2"
in the order they first talk. Matching them to real names is a separate, later step.
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from .transcribe import Segment, load_wav

log = logging.getLogger(__name__)

HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()
DIARIZE_MODEL = os.environ.get("DIARIZE_MODEL", "pyannote/speaker-diarization-community-1")
# Optional hints; leave empty to let the model decide how many people spoke.
MIN_SPEAKERS = int(os.environ.get("DIARIZE_MIN_SPEAKERS", "0") or 0)
MAX_SPEAKERS = int(os.environ.get("DIARIZE_MAX_SPEAKERS", "0") or 0)
SAMPLE_RATE = 16000
# Speed settings. pyannote's defaults are batch size 1 and a window that moves 10% of its
# length (1 s) at a time. Batching gives the same result faster. A larger step does less work
# but can blur where one speaker stops and the next starts; app/bench.py measures both.
BATCH_SIZE = int(os.environ.get("DIARIZE_BATCH_SIZE", "32") or 1)
STEP = float(os.environ.get("DIARIZE_STEP", "0.1") or 0.1)


@dataclass
class Turn:
    start: float
    end: float
    speaker: str  # the model's own label, e.g. SPEAKER_00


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
    return _pipeline


def tune(pipeline, batch_size: int, step: float) -> None:
    """Applies the speed settings to a loaded pipeline. They are plain attributes, so they
    can be changed between runs (the benchmark does this)."""
    pipeline.segmentation_batch_size = batch_size
    pipeline.embedding_batch_size = batch_size
    seg = pipeline._segmentation
    pipeline.segmentation_step = step
    seg.step = step * seg.duration
    log.info("diarization: batch size %d, window step %.0f%% (%.1f s)", batch_size, step * 100, seg.step)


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


def label_segments(segments: list[Segment], turns: list[Turn]) -> list[str | None]:
    """Gives each transcript segment the speaker who talks the most during it, renamed to
    "Speaker 1", "Speaker 2"... in order of first appearance. A segment that overlaps no
    turn (silence the model skipped) takes the nearest turn's speaker."""
    if not turns:
        return [None] * len(segments)

    raw: list[str] = []
    for seg in segments:
        overlap: dict[str, float] = {}
        for t in turns:
            o = min(seg.end, t.end) - max(seg.start, t.start)
            if o > 0:
                overlap[t.speaker] = overlap.get(t.speaker, 0.0) + o
        if overlap:
            raw.append(max(overlap, key=overlap.get))
        else:
            mid = (seg.start + seg.end) / 2
            raw.append(min(turns, key=lambda t: abs((t.start + t.end) / 2 - mid)).speaker)

    names: dict[str, str] = {}
    for r in raw:
        names.setdefault(r, f"Speaker {len(names) + 1}")
    return [names[r] for r in raw]


def speaker_labels(wav: Path, segments: list[Segment]) -> list[str | None]:
    """The whole stage: one label per segment, or all None when it is off or fails."""
    if not enabled():
        log.info("HF_TOKEN not set, skipping speaker labels")
        return [None] * len(segments)
    try:
        turns = diarize(wav)
    except Exception:
        log.exception("speaker labelling failed, continuing without speaker labels")
        return [None] * len(segments)
    labels = label_segments(segments, turns)
    log.info("found %d speaker(s)", len({lab for lab in labels if lab}))
    return labels
