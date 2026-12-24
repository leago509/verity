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
- speaker labels: pyannote as it comes (batch size 1, window step 10%) vs our settings and
  larger steps. "Same speaker" is the share of words that get the same speaker as in the first
  row, after matching up the label names (Speaker 1 in one run may be Speaker 2 in another).
- speaker accuracy, with --speakers (a text file of who really spoke when, one turn per line:
  start seconds, end seconds, name; Audacity's "Export Labels" writes exactly this). "Wrong"
  is the share of speaking time shown under the wrong person, "unlabelled" the share shown
  under nobody. Both are given for whole blocks (how it used to work) and for lines cut at
  speaker changes. Moments where two people talk at once are left out, because the transcript
  can only show one of them. "DER" is the standard diarization error rate, overlaps included.
- with --meeting, also how long each stage took the last time that meeting was processed.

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

# (turn batch size, fingerprint batch size, window step, share fingerprint work)
DIARIZE_CONFIGS = [(1, 1, 0.1, False), (32, 32, 0.1, False), (32, 6, 0.1, True), (32, 6, 0.2, True), (32, 6, 0.3, True)]


def read_speakers(path: Path) -> list[tuple[float, float, str]]:
    """The --speakers file. Accepts tabs or spaces between the columns, and names with spaces."""
    turns = []
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip() or line.startswith(("#", "\\")):  # Audacity adds "\\" lines for frequencies
            continue
        parts = line.split(None, 2)
        try:
            start, end, name = float(parts[0]), float(parts[1]), parts[2].strip()
        except (ValueError, IndexError):
            raise SystemExit(f"{path} line {n}: expected 'start end name', got {line!r}")
        if end <= start:
            raise SystemExit(f"{path} line {n}: the end is not after the start")
        turns.append((start, end, name))
    if not turns:
        raise SystemExit(f"{path} has no speaker turns in it")
    return turns


def speaker_error(reference: list[tuple[float, float, str]], lines: list[tuple[float, float, str | None]]) -> tuple[float, float]:
    """(wrong, unlabelled): shares of the time when exactly one person really talks. Each
    detected speaker is paired with at most one real person, choosing the pairing that gives
    the most agreement, so merging two people into one counts as an error."""
    step = 0.01
    talking = Counter()  # (real person, shown speaker) -> number of 10 ms steps
    size = int(max(e for _, e, _ in reference) / step) + 1
    real: list = [None] * size
    for start, end, name in reference:
        for i in range(round(start / step), min(size, round(end / step))):
            real[i] = name if real[i] in (None, name) else False  # False = two people at once
    shown: list = [None] * size
    for start, end, name in lines:
        for i in range(max(0, round(start / step)), min(size, round(end / step))):
            shown[i] = name
    for r, s in zip(real, shown):
        if r:
            talking[(r, s)] += 1
    total = sum(talking.values())
    if not total:
        return 0.0, 0.0
    missing = sum(n for (_, s), n in talking.items() if s is None)
    return (total - missing - _best_pairing(talking)) / total, missing / total


def _best_pairing(talking: Counter) -> int:
    people = sorted({r for r, _ in talking})
    voices = sorted({s for _, s in talking if s is not None})
    best = {0: 0}  # bitmask of people already paired -> most agreement so far
    for v in voices:
        nxt = dict(best)  # this voice may also stay unpaired
        for used, score in best.items():
            for i, p in enumerate(people):
                if not used & (1 << i):
                    key = used | (1 << i)
                    nxt[key] = max(nxt.get(key, 0), score + talking[(p, v)])
        best = nxt
    return max(best.values())


def diarization_error_rate(reference, turns) -> float | None:
    """The standard DER, with pyannote's own scorer and its usual 0.25 s tolerance either side
    of a turn's edges (collar=0.5 in that library means 0.25 s each way)."""
    try:
        from pyannote.core import Annotation, Segment
        from pyannote.metrics.diarization import DiarizationErrorRate
    except ImportError:
        return None

    def annotation(rows):
        a = Annotation()
        for i, (start, end, name) in enumerate(rows):
            a[Segment(start, end), i] = name
        return a

    return float(DiarizationErrorRate(collar=0.5)(annotation(reference), annotation(turns)))


def whole_blocks(segments, turns) -> list[tuple[float, float, str | None]]:
    """The labelling used before lines were cut at speaker changes, for comparison."""
    from .pipeline.diarize import speaker_at

    return [(s.start, s.end, speaker_at(s.start, s.end, turns)) for s in segments]


def word_speakers(segments, turns) -> list[str | None]:
    from .pipeline.diarize import speaker_at

    return [speaker_at(w.start, w.end, turns) for s in segments for w in (s.words or [s])]


def print_stage_times(meeting_id: int, seconds: float) -> dict:
    """What the worker recorded the last time it processed this meeting."""
    from .db import SessionLocal
    from .models import Meeting

    db = SessionLocal()
    try:
        times = dict(db.get(Meeting, meeting_id).stage_seconds or {})
    finally:
        db.close()
    if not times:
        print("No stage times are stored for this meeting. Process it again to record them.\n")
        return {}
    total = sum(times.values())
    print("Last full run of this meeting")
    for stage, t in times.items():
        print(f"  {stage:<14}{t:>8.1f}s{t / total if total else 0:>7.0%}")
    print(f"  {'total':<14}{total:>8.1f}s  ({seconds / total if total else 0:.1f}x real time; the report's target is 4x)\n")
    return times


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
                    help="skip the two slow, unshared runs; compare against our settings instead")
    ap.add_argument("--skip-whisper", action="store_true", help="only benchmark speaker labelling")
    ap.add_argument("--skip-diarization", action="store_true", help="only benchmark transcription")
    ap.add_argument("--models", default="", help="Whisper models to compare, e.g. base,small,distil-small.en")
    ap.add_argument("--beams", default="5", help="beam sizes to compare, e.g. 1,5")
    ap.add_argument("--reference", type=Path, help="text file with what was really said, for WER")
    ap.add_argument("--speakers", type=Path, help="text file with who really spoke when, for speaker accuracy")
    ap.add_argument("--json", type=Path, help="also write the results to this file")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    from .pipeline import diarize, fingerprints, transcribe
    from .pipeline.cleanup import Stats, clean
    from .pipeline.cpu import cpu_threads

    work = Path(tempfile.mkdtemp(prefix="verity-bench-"))
    results: dict = {"cpu_threads": cpu_threads()}
    try:
        wav = args.wav or audio_for_meeting(args.meeting, work)
        seconds = len(transcribe.load_wav(wav)) / 16000
        results["audio_seconds"] = round(seconds, 1)
        print(f"\nRecording: {seconds / 60:.1f} min, CPU threads: {results['cpu_threads']}\n")

        if args.meeting:
            results["stage_seconds"] = print_stage_times(args.meeting, seconds)
        truth = read_speakers(args.speakers) if args.speakers else None  # fail now, not at the end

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
            model = pipeline._embedding.model_
            configs = DIARIZE_CONFIGS[2:] if args.skip_baseline else DIARIZE_CONFIGS
            first_words = None
            print("\nSpeaker labelling")
            print(f"  {'batches':>8}{'shared':>8}{'step':>6}{'time':>9}{'x real time':>13}{'speakers':>10}{'same speaker':>14}"
                  + (f"{'DER':>8}{'wrong: blocks':>15}{'wrong: lines':>14}{'unlabelled':>12}" if truth else ""))
            results["diarization"] = []
            for batch, embed_batch, step, shared in configs:
                diarize.tune(pipeline, batch, step, embed_batch)
                (fingerprints.share_windows if shared else fingerprints.unshare_windows)(model)
                turns, t = timed(lambda: diarize.diarize(wav, pipeline))
                labelled = diarize.label_segments(segs, turns)
                words = word_speakers(segs, turns)
                if first_words is None:
                    first_words = words
                agree = same_speaker(first_words, words)
                speakers = len({x for x in labelled.speakers if x})
                row = {"batch_size": batch, "embed_batch_size": embed_batch, "shared": shared, "step": step,
                       "seconds": round(t, 1), "speakers": speakers, "same_speaker": round(agree, 3)}
                text = (f"  {f'{batch}/{embed_batch}':>8}{'yes' if shared else 'no':>8}{step:>6.0%}{t:>8.1f}s"
                        f"{seconds / t:>12.1f}x{speakers:>10}{agree:>14.0%}")
                if truth:
                    der = diarization_error_rate(truth, [(x.start, x.end, x.speaker) for x in turns])
                    before, _ = speaker_error(truth, whole_blocks(segs, turns))
                    lines = [(x.start, x.end, who) for x, who in zip(labelled.segments, labelled.speakers)]
                    wrong, missing = speaker_error(truth, lines)
                    row |= {"der": der and round(der, 4), "wrong_whole_blocks": round(before, 4),
                            "wrong_lines": round(wrong, 4), "unlabelled_lines": round(missing, 4)}
                    text += f"{'-' if der is None else f'{der:.1%}':>8}{before:>15.1%}{wrong:>14.1%}{missing:>12.1%}"
                print(text)
                results["diarization"].append(row)
            print("\n'same speaker' is measured against the first row.")
            if truth:
                print("'blocks' is the old labelling, 'lines' the current one. Lower is better.")
        if args.json:
            args.json.write_text(json.dumps(results, indent=2))
            print(f"\nSaved to {args.json}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
