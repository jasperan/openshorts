"""What is installed and what will be used."""

import re
import shutil
import subprocess

from . import llm
from .config import settings
from .transcript import whisper_choice


def report() -> dict:
    model, device = whisper_choice()
    return {
        "ffmpeg": _ffmpeg_version(),
        "whisper": {"model": model, "device": "GPU" if device == "cuda" else "CPU"},
        "ollama": llm.status(),
        "home": str(settings.home),
        "free_gb": round(_free_bytes() / 1e9, 1),
    }


def _ffmpeg_version() -> str | None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return None
    first = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split("\n")[0]
    found = re.search(r"version (\S+)", first)
    return found[1] if found else "unknown"


def _free_bytes() -> int:
    folder = settings.home
    while not folder.exists():
        folder = folder.parent
    return shutil.disk_usage(folder).free


def lines() -> tuple[list[tuple[str, str, str]], bool]:
    """(mark, name, detail) for the terminal, and whether clips can be made at all."""
    state = report()
    ollama = state["ollama"]
    if ollama["ready"]:
        picker = ("ok", "Moment picker", f"{ollama['model']} on {ollama['host']}")
    elif ollama["running"]:
        picker = ("--", "Moment picker", f"rules only. For better picks run: ollama pull {ollama['model']}")
    else:
        picker = ("--", "Moment picker", f"rules only. Nothing answers at {ollama['host']}: https://ollama.com")
    whisper = state["whisper"]
    return [
        ("ok", "FFmpeg", state["ffmpeg"])
        if state["ffmpeg"]
        else ("no", "FFmpeg", "missing: https://ffmpeg.org/download.html"),
        ("ok", "Whisper", f"{whisper['model']} on the {whisper['device']}"),
        picker,
        (
            "ok" if state["free_gb"] > 5 else "--",
            "Disk",
            f"{state['free_gb']:.0f} GB free, projects in {state['home']}",
        ),
    ], bool(state["ffmpeg"])
