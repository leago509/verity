"""Stage 2: speech to text with faster-whisper (runs on CPU, no GPU needed)."""

import logging
import os
import wave
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "base")  # tiny | base | small | medium ...
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu")  # cpu | cuda
WHISPER_COMPUTE = os.environ.get("WHISPER_COMPUTE", "int8")  # int8 is the fast CPU choice
WHISPER_LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "")  # "" = detect automatically
# Words Whisper should expect: names of people, products, places. e.g. "Capri, Abdullah, Verity".
WHISPER_PROMPT = os.environ.get("WHISPER_PROMPT", "").strip()
MODEL_CACHE_DIR = os.environ.get("MODEL_CACHE_DIR", "/models")


@dataclass
class Segment:
    start: float  # seconds from the start of the recording
    end: float
    text: str


_model = None


def get_model():
    """Loads the model once per worker process. The first call downloads it (about 150 MB
    for 'base') into MODEL_CACHE_DIR, so later runs and restarts are fast."""
    global _model
    if _model is None:
        from faster_whisper import WhisperModel  # imported here: only the worker needs it

        log.info("loading whisper model %s (%s, %s)", WHISPER_MODEL, WHISPER_DEVICE, WHISPER_COMPUTE)
        _model = WhisperModel(
            WHISPER_MODEL,
            device=WHISPER_DEVICE,
            compute_type=WHISPER_COMPUTE,
            download_root=MODEL_CACHE_DIR,
        )
    return _model


def load_wav(wav: Path):
    """Reads our own 16 kHz mono WAV straight into memory. Passing the array (instead of a
    file path) means faster-whisper never has to decode audio itself, which avoids version
    clashes with its audio library (PyAV)."""
    import numpy as np

    with wave.open(str(wav), "rb") as f:
        frames = f.readframes(f.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(wav: Path) -> list[Segment]:
    segments, info = get_model().transcribe(
        load_wav(wav),
        language=WHISPER_LANGUAGE or None,
        vad_filter=True,  # skip silence: faster, and avoids made-up text over quiet parts
        # Gentler than the defaults so short or quiet words (a name said on its own) are kept.
        vad_parameters={"threshold": 0.35, "min_silence_duration_ms": 1000, "speech_pad_ms": 400},
        beam_size=5,
        initial_prompt=(f"Names and terms in this meeting: {WHISPER_PROMPT}." if WHISPER_PROMPT else None),
        hotwords=WHISPER_PROMPT or None,
    )
    log.info("detected language %s (%.0f%%)", info.language, info.language_probability * 100)
    result = []
    for s in segments:  # `segments` is a generator: the real work happens as we loop
        text = s.text.strip()
        if text:
            result.append(Segment(start=round(s.start, 2), end=round(s.end, 2), text=text))
    return result
