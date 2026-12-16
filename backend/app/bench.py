"""Speed benchmark for transcription and speaker labelling, run inside the worker container.

    docker compose exec worker python -m app.bench --meeting 14
    docker compose exec worker python -m app.bench --wav /data/uploads/some.wav --skip-baseline

It runs one recording through several settings and prints, for each, how long it took and
how far its result moved from the default settings:

- transcription: one-piece-at-a-time decoding vs batched decoding. "Same words" compares the
  two transcripts word by word (100% = identical text).
- speaker labels: pyannote's defaults (batch size 1, window step 10%) vs batched runs with
  larger steps. "Same speaker" is the share of transcript segments that get the same speaker
  as the defaults, after matching up the label names (Speaker 1 in one run may be Speaker 2
  in another).

Nothing is saved to the database. Numbers go to the screen and, with --json, to a file.
"""

import argparse
import difflib
import json
import logging
import shutil
import tempfile
import time
from collections import Counter
from pathlib import Path

log = logging.getLogger("bench")

DIARIZE_CONFIGS = [(1, 0.1), (32, 0.1), (32, 0.2), (32, 0.3)]  # (batch size, window step)


def same_speaker(reference: list[str | None], other: list[str | None]) -> float:
    """Share of segments whose label in `other` maps to the same label in `reference`.
    Each label in `other` is mapped to the reference label it overlaps most."""
    pairs = [(o, r) for o, r in zip(other, reference) if o and r]
    if not pairs:
        return 0.0
    best: dict[str, str] = {}
    for o in {o for o, _ in pairs}:
        best[o] = Counter(r for oo, r in pairs if oo == o).most_common(1)[0][0]
    return sum(best[o] == r for o, r in pairs) / len(pairs)


def same_words(a: list[str], b: list[str]) -> float:
    words_a = " ".join(a).lower().split()
    words_b = " ".join(b).lower().split()
    return difflib.SequenceMatcher(None, words_a, words_b, autojunk=False).ratio()


def audio_for_meeting(meeting_id: int, work: Path) -> Path:
    from .db import SessionLocal
    from .models import Meeting
    from .pipeline import audio

    db = SessionLocal()
    try:
        m = db.get(Meeting, meeting_id)
        if m is None:
            raise SystemExit(f"meeting {meeting_id} not found")
        parts = [Path(p.file_path) for p in m.parts] or [Path(m.file_path)]
    finally:
        db.close()
    wav = work / "audio.wav"
    audio.prepare_audio(parts, wav)
    return wav


def timed(fn):
    t = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - t


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--meeting", type=int, help="use this meeting's recording")
    src.add_argument("--wav", type=Path, help="use this 16 kHz mono WAV file")
    ap.add_argument("--skip-baseline", action="store_true",
                    help="skip pyannote's slow defaults (batch 1); compare against batch 32 / step 10%% instead")
    ap.add_argument("--skip-whisper", action="store_true", help="only benchmark speaker labelling")
    ap.add_argument("--json", type=Path, help="also write the results to this file")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    from .pipeline import diarize, transcribe
    from .pipeline.cpu import cpu_threads

    work = Path(tempfile.mkdtemp(prefix="verity-bench-"))
    results: dict = {"cpu_threads": cpu_threads()}
    try:
        wav = args.wav or audio_for_meeting(args.meeting, work)
        seconds = len(transcribe.load_wav(wav)) / 16000
        results["audio_seconds"] = round(seconds, 1)
        print(f"\nRecording: {seconds / 60:.1f} min, CPU threads: {results['cpu_threads']}\n")

        # ---- transcription
        transcribe.get_model()  # load once, so model loading is not timed
        segs, t_batched = timed(lambda: transcribe.transcribe(wav, batch_size=8))
        rows = [("batched (8)", t_batched, len(segs), "")]
        if not args.skip_whisper:
            seq, t_seq = timed(lambda: transcribe.transcribe(wav, batch_size=0))
            rows.insert(0, ("one at a time", t_seq, len(seq), ""))
            rows[1] = ("batched (8)", t_batched, len(segs), f"{same_words([s.text for s in seq], [s.text for s in segs]):.0%}")
        print("Transcription")
        print(f"  {'setting':<16}{'time':>9}{'x real time':>13}{'segments':>10}{'same words':>12}")
        for name, t, n, same in rows:
            print(f"  {name:<16}{t:>8.1f}s{seconds / t:>12.1f}x{n:>10}{same:>12}")
        results["transcription"] = [
            {"setting": n, "seconds": round(t, 1), "segments": c, "same_words": s} for n, t, c, s in rows
        ]

        # ---- speaker labels
        if not diarize.enabled():
            print("\nSpeaker labelling skipped: HF_TOKEN is not set.")
        else:
            pipeline = diarize.get_pipeline()
            configs = DIARIZE_CONFIGS[1:] if args.skip_baseline else DIARIZE_CONFIGS
            reference = None
            print("\nSpeaker labelling")
            print(f"  {'batch':>5}{'step':>7}{'time':>9}{'x real time':>13}{'speakers':>10}{'same speaker':>14}")
            results["diarization"] = []
            for batch, step in configs:
                diarize.tune(pipeline, batch, step)
                turns, t = timed(lambda: diarize.diarize(wav, pipeline))
                labels = diarize.label_segments(segs, turns)
                if reference is None:
                    reference = labels
                agree = same_speaker(reference, labels)
                speakers = len({x for x in labels if x})
                print(f"  {batch:>5}{step:>6.0%}{t:>8.1f}s{seconds / t:>12.1f}x{speakers:>10}{agree:>14.0%}")
                results["diarization"].append(
                    {"batch_size": batch, "step": step, "seconds": round(t, 1),
                     "speakers": speakers, "same_speaker": round(agree, 3)}
                )
            print("\n'same speaker' is measured against the first row.")
        if args.json:
            args.json.write_text(json.dumps(results, indent=2))
            print(f"\nSaved to {args.json}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
