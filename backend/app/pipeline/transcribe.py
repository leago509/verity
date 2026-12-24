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
# Batched decoding: cuts the audio at silences and decodes several pieces at once. Faster on
# long recordings; 0 turns it off (the original one-piece-at-a-time decoding).
WHISPER_BATCH_SIZE = int(os.environ.get("WHISPER_BATCH_SIZE", "8") or 0)
# How many candidate transcriptions Whisper compares at each step. 5 is more accurate, 1 is
# about twice as fast. app/bench.py measures both on a real recording.
WHISPER_BEAM_SIZE = int(os.environ.get("WHISPER_BEAM_SIZE", "5") or 5)


@dataclass
class Word:
    """One word as Whisper wrote it: `text` keeps its leading space and punctuation."""

    start: float
    end: float
    text: str


@dataclass
class Segment:
    start: float  # seconds from the start of the recording
    end: float
    text: str
    # Whisper's own confidence numbers, used by cleanup.py. None when unknown.
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    compression_ratio: float | None = None
    # When each word was said. Batched decoding returns blocks of up to 30 seconds that can hold
    # several people, so diarize.py needs these to cut a block where the speaker changes.
    words: list[Word] | None = None


_models: dict = {}


def get_model(name: str | None = None):
    """Loads a model once per worker process. The first call downloads it (about 150 MB
    for 'base') into MODEL_CACHE_DIR, so later runs and restarts are fast."""
    name = name or WHISPER_MODEL
    if name not in _models:
        from faster_whisper import WhisperModel  # imported here: only the worker needs it

        from .cpu import cpu_threads

        threads = cpu_threads()
        log.info("loading whisper model %s (%s, %s, %d threads)", name, WHISPER_DEVICE, WHISPER_COMPUTE, threads)
        # faster-whisper uses 4 threads unless told otherwise, however many cores there are
        _models[name] = WhisperModel(
            name,
            device=WHISPER_DEVICE,
            compute_type=WHISPER_COMPUTE,
            download_root=MODEL_CACHE_DIR,
            cpu_threads=threads,
        )
    return _models[name]


def load_wav(wav: Path):
    """Reads our own 16 kHz mono WAV straight into memory. Passing the array (instead of a
    file path) means faster-whisper never has to decode audio itself, which avoids version
    clashes with its audio library (PyAV)."""
    import numpy as np

    with wave.open(str(wav), "rb") as f:
        frames = f.readframes(f.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


_batched: dict = {}


def get_batched(name: str | None = None):
    name = name or WHISPER_MODEL
    if name not in _batched:
        from faster_whisper import BatchedInferencePipeline

        _batched[name] = BatchedInferencePipeline(model=get_model(name))
    return _batched[name]


def transcribe(
    wav: Path,
    batch_size: int | None = None,
    model: str | None = None,
    beam_size: int | None = None,
    clean: bool = True,
) -> list[Segment]:
    """The arguments override the settings above (the benchmark uses this). With `clean`,
    known Whisper mistakes are removed (see cleanup.py)."""
    batch = WHISPER_BATCH_SIZE if batch_size is None else batch_size
    options = dict(
        language=WHISPER_LANGUAGE or None,
        vad_filter=True,  # skip silence: faster, and avoids made-up text over quiet parts
        # Gentler than the defaults so short or quiet words (a name said on its own) are kept.
        vad_parameters={"threshold": 0.35, "min_silence_duration_ms": 1000, "speech_pad_ms": 400},
        beam_size=beam_size or WHISPER_BEAM_SIZE,
        initial_prompt=(f"Names and terms in this meeting: {WHISPER_PROMPT}." if WHISPER_PROMPT else None),
        hotwords=WHISPER_PROMPT or None,
        word_timestamps=True,  # see Segment.words
    )
    audio = load_wav(wav)
    if batch > 0:
        segments, info = get_batched(model).transcribe(audio, batch_size=batch, **options)
    else:
        segments, info = get_model(model).transcribe(audio, **options)
    log.info("detected language %s (%.0f%%)", info.language, info.language_probability * 100)
    result = []
    for s in segments:  # `segments` is a generator: the real work happens as we loop
        text = s.text.strip()
        if text:
            result.append(
                Segment(
                    # plain floats: with word times on, Whisper gives numpy numbers, which PostgreSQL rejects
                    start=round(float(s.start), 2),
                    end=round(float(s.end), 2),
                    text=text,
                    avg_logprob=getattr(s, "avg_logprob", None),
                    no_speech_prob=getattr(s, "no_speech_prob", None),
                    compression_ratio=getattr(s, "compression_ratio", None),
                    words=[Word(float(w.start), float(w.end), w.word) for w in getattr(s, "words", None) or []] or None,
                )
            )
    if clean:
        from .cleanup import clean as clean_up

        result = clean_up(result)
    return result
