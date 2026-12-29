"""Getting a video from a link."""

import logging
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from .media import MediaError

quiet = logging.getLogger("openshorts.yt_dlp")  # its errors reach us as exceptions, so it need not print them too
quiet.addHandler(logging.NullHandler())
quiet.propagate = False


def check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise MediaError("That is not a link. It should start with https://")
    return url


def download(url: str, folder: Path, progress: Callable[[float], None] = lambda _: None) -> tuple[Path, str]:
    """Save the video as source.mp4 (or .webm, .mkv) in `folder`. Returns the file and its title."""
    import yt_dlp

    url = check_url(url)
    done: dict[str, float] = {}

    def on_progress(state: dict) -> None:
        total = state.get("total_bytes") or state.get("total_bytes_estimate")
        if total:
            done[state.get("filename", "")] = state.get("downloaded_bytes", 0) / total
            progress(min(0.99, sum(done.values()) / max(2, len(done))))  # picture and sound arrive separately

    cookies = _cookies()
    options = {
        "format": "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "outtmpl": str(folder / "source.%(ext)s"),
        "merge_output_format": "mp4/mkv",
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "logger": quiet,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "progress_hooks": [on_progress],
        "js_runtimes": {"deno": {}, "node": {}},
        **({"cookiefile": cookies} if cookies else {}),
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as error:
        raise MediaError(_explain(str(error))) from error
    finally:
        if cookies and "YOUTUBE_COOKIES" in os.environ:
            Path(cookies).unlink(missing_ok=True)
    files = [p for p in folder.glob("source.*") if p.suffix not in (".part", ".ytdl")]
    if not files:
        raise MediaError("The site offered no video for that link")
    return max(files, key=lambda p: p.stat().st_size), (info or {}).get("title") or "Untitled"


def _cookies() -> str | None:
    """A Netscape cookie file: a path in OPENSHORTS_COOKIES_FILE, or the text itself in YOUTUBE_COOKIES."""
    if path := os.environ.get("OPENSHORTS_COOKIES_FILE"):
        return path
    if text := os.environ.get("YOUTUBE_COOKIES"):
        handle, name = tempfile.mkstemp(prefix="openshorts_", suffix=".txt")  # created readable by this user only
        with os.fdopen(handle, "w") as file:
            file.write(text)
        return name
    return None


def _explain(message: str) -> str:
    message = message.removeprefix("ERROR: ")
    if "not a bot" in message or "429" in message:
        return (
            "YouTube refused this machine's address. Download the video in your browser and drop the file here, "
            "or set OPENSHORTS_COOKIES_FILE."
        )
    if "Unsupported URL" in message:
        return "No video was found at that link."
    return f"The download failed: {message.splitlines()[0][:300]}"
