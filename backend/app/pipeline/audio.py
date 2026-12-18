"""Stage 1: turn the uploaded recording part(s) into one 16 kHz mono WAV file, which is what
the speech model wants. Video files (MP4, MKV ...) are fine: only the audio track is used."""

import shutil
import subprocess
from pathlib import Path

from . import PipelineError

SAMPLE_RATE = 16000


def _require(tool: str) -> None:
    if shutil.which(tool) is None:
        raise PipelineError(f"{tool} is not installed on the server")


def probe_duration(path: Path) -> float:
    """Length of an audio file in seconds."""
    _require("ffprobe")
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(res.stdout.strip())
    except ValueError:
        raise PipelineError("Could not read the length of the recording")


def has_audio(path: Path) -> bool:
    """True if the file contains at least one audio stream."""
    _require("ffprobe")
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    return res.returncode == 0 and bool(res.stdout.strip())


def build_command(parts: list[Path], out: Path) -> list[str]:
    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
    for p in parts:
        cmd += ["-i", str(p)]
    if len(parts) == 1:
        cmd += ["-map", "0:a:0"]
    else:  # join the parts, in order, into one continuous recording
        inputs = "".join(f"[{i}:a:0]" for i in range(len(parts)))
        cmd += ["-filter_complex", f"{inputs}concat=n={len(parts)}:v=0:a=1[a]", "-map", "[a]"]
    return cmd + ["-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), str(out)]


def prepare_audio(parts: list[Path], out: Path) -> float:
    """Merges `parts` (in order) into `out`. Returns the duration in seconds."""
    _require("ffmpeg")
    missing = [p.name for p in parts if not p.exists()]
    if missing:
        raise PipelineError(f"Recording file is missing on the server: {', '.join(missing)}")
    for p in parts:
        if not has_audio(p):
            # also catches files that are not media at all
            raise PipelineError(f"No audio track found in {p.name}" if len(parts) > 1 else "No audio track found in the recording")
    out.parent.mkdir(parents=True, exist_ok=True)

    res = subprocess.run(build_command(parts, out), capture_output=True, text=True)
    if res.returncode != 0:
        detail = (res.stderr or "").strip().splitlines()
        text = " ".join(detail[-3:]) if detail else "unknown error"
        raise PipelineError(f"Could not read the recording: {text[:300]}")
    return probe_duration(out)
