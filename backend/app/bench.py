"""Speed benchmark for transcription and speaker labelling, run inside the worker container.

    docker compose exec worker python -m app.bench --meeting 14
    docker compose exec worker python -m app.bench --meeting 14 --models base,small --beams 1,5 \
        --reference /data/uploads/meeting14-reference.txt --skip-diarization
    docker compose exec worker python -m app.bench --wav /data/uploads/some.wav --skip-baseline

It runs one recording through several settings and prints, for each, how long it took and
how far its result moved from the default settings:

- transcription: each model and beam size, batched. With --reference (a text file of what
  was really said), "WER" is the word error rate: the share of words wrong, missing or
  added (the report's target is 10% or less). Without one, each run is compared with the
  first model listed instead, which only shows how much the models disagree.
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


def _words(text: str) -> list[str]:
    import re

    return re.sub(r"[^a-z0-9' ]", " ", text.lower().replace("-", " ")).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    """(substitutions + deletions + insertions) / words in the reference, by edit distance
    over words. Punctuation and case are ignored."""
    ref, hyp = _words(reference), _words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1] / len(ref)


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
    ap.add_argument("--skip-diarization", action="store_true", help="only benchmark transcription")
    ap.add_argument("--models", default="", help="Whisper models to compare, e.g. base,small,distil-small.en")
    ap.add_argument("--beams", default="5", help="beam sizes to compare, e.g. 1,5")
    ap.add_argument("--reference", type=Path, help="text file with what was really said, for WER")
    ap.add_argument("--json", type=Path, help="also write the results to this file")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    from .pipeline import diarize, transcribe
    from .pipeline.cleanup import Stats, clean
    from .pipeline.cpu import cpu_threads

    work = Path(tempfile.mkdtemp(prefix="verity-bench-"))
    results: dict = {"cpu_threads": cpu_threads()}
    try:
        wav = args.wav or audio_for_meeting(args.meeting, work)
        seconds = len(transcribe.load_wav(wav)) / 16000
        results["audio_seconds"] = round(seconds, 1)
        print(f"\nRecording: {seconds / 60:.1f} min, CPU threads: {results['cpu_threads']}\n")

        # ---- transcription
        models = [m.strip() for m in args.models.split(",") if m.strip()] or [transcribe.WHISPER_MODEL]
        beams = [int(b) for b in args.beams.split(",") if b.strip()]
        reference = args.reference.read_text(encoding="utf-8") if args.reference else None
        segs = None
        rows = []
        if not args.skip_whisper:
            print("Transcription" + (" (WER against your reference)" if reference else ""))
            print(f"  {'model':<18}{'beam':>5}{'batched':>9}{'time':>9}{'x real time':>13}"
                  f"{'WER' if reference else 'differs':>10}{'cleaned':>9}")
            first_text = None
            settings = [(m, b, 8) for m in models for b in beams]
            settings.append((models[0], beams[-1], 0))  # one-at-a-time decoding, for comparison
            for model, beam, batch in settings:
                transcribe.get_model(model)  # load (and download) first, so it is not timed
                raw, t = timed(lambda: transcribe.transcribe(wav, batch_size=batch, model=model, beam_size=beam, clean=False))
                stats = Stats()
                cleaned = clean(raw, stats)
                text = " ".join(x.text for x in cleaned)
                if first_text is None:
                    first_text, segs = text, cleaned
                score = word_error_rate(reference, text) if reference else word_error_rate(first_text, text)
                print(f"  {model:<18}{beam:>5}{'yes' if batch else 'no':>9}{t:>8.1f}s{seconds / t:>12.1f}x"
                      f"{score:>10.1%}{stats.total():>9}")
                rows.append({"model": model, "beam_size": beam, "batched": bool(batch), "seconds": round(t, 1),
                             "wer" if reference else "differs_from_first": round(score, 4),
                             "segments": len(cleaned), "cleaned_up": stats.total()})
            print("  'cleaned' = segments removed or fixed by the transcript clean-up.")
        results["transcription"] = rows
        if segs is None:  # needed for speaker labels
            segs = transcribe.transcribe(wav)

        # ---- speaker labels
        if args.skip_diarization:
            pass
        elif not diarize.enabled():
            print("\nSpeaker labelling skipped: HF_TOKEN is not set.")
        else:
            pipeline = diarize.get_pipeline()
            configs = DIARIZE_CONFIGS[1:] if args.skip_baseline else DIARIZE_CONFIGS
            ref_labels = None
            print("\nSpeaker labelling")
            print(f"  {'batch':>5}{'step':>7}{'time':>9}{'x real time':>13}{'speakers':>10}{'same speaker':>14}")
            results["diarization"] = []
            for batch, step in configs:
                diarize.tune(pipeline, batch, step)
                turns, t = timed(lambda: diarize.diarize(wav, pipeline))
                labels = diarize.label_segments(segs, turns)
                if ref_labels is None:
                    ref_labels = labels
                agree = same_speaker(ref_labels, labels)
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
