"""Publishing to TikTok, Instagram and YouTube through Upload-Post."""

import logging
import mimetypes
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Header

from ..media import MediaError
from .common import client, reason

API = "https://api.upload-post.com/api"
PLATFORMS = ("tiktok", "instagram", "youtube")
YOUTUBE_TITLE = 100  # YouTube refuses longer titles

log = logging.getLogger(__name__)
router = APIRouter()


def send(
    video: Path, *, key: str, user: str, platforms: list[str], title: str, description: str, scheduled: str | None,
    timezone: str, thumbnail: Path | None = None, ai_generated: bool = False,
) -> dict:  # fmt: skip
    """Upload a video and return Upload-Post's answer. The platforms receive it later, so success means accepted.

    `scheduled` is an ISO date and time. Without an offset it is a wall clock time in `timezone`.
    `ai_generated` sets the disclosure label of every platform.
    """
    if not user.strip():
        raise MediaError("Choose an Upload-Post profile in Settings")
    if not platforms or set(platforms) - set(PLATFORMS):
        raise MediaError("Choose TikTok, Instagram or YouTube")
    if not video.is_file():
        raise MediaError("The video file is gone")
    title = title.strip()
    text = description.strip() or title
    data = {"user": user.strip(), "title": title, "platform[]": platforms, "async_upload": "true"}
    if ai_generated:
        data["is_ai_generated"] = "true"
    if scheduled:
        data |= {"scheduled_date": _moment(scheduled, timezone), "timezone": timezone or "UTC"}
    if "tiktok" in platforms:
        data["tiktok_title"] = text
    if "instagram" in platforms:
        data |= {"instagram_title": text, "media_type": "REELS"}
    if "youtube" in platforms:
        data |= {"youtube_title": title[:YOUTUBE_TITLE], "youtube_description": text, "privacyStatus": "public"}

    with ExitStack() as stack:
        files = {
            name: (f"{name}{path.suffix}", stack.enter_context(path.open("rb")), _mime(path))
            for name, path in (("video", video), ("thumbnail", thumbnail))
            if path
        }
        # httpx reads open files in small pieces while it sends them.
        answer = _call("POST", "/upload", key, httpx.Timeout(60, read=300), data=data, files=files)
    log.info("Sent a video to %s", ", ".join(platforms))
    return answer


def profiles(key: str) -> list[dict]:
    """The profiles of an Upload-Post account and the platforms each is connected to."""
    found = _call("GET", "/uploadposts/users", key, 30).get("profiles") or []
    return [
        {
            "username": profile["username"],
            "connected": [name for name in PLATFORMS if (profile.get("social_accounts") or {}).get(name)],
        }
        for profile in found
        if profile.get("username")
    ]


def _call(method: str, path: str, key: str, timeout: float | httpx.Timeout, **body) -> dict:
    key = key.strip()
    if not key:
        raise MediaError("The Upload-Post key is missing. Add it in Settings.")
    if not key.isascii() or not key.isprintable():
        raise MediaError("The Upload-Post key contains characters that do not belong in a key.")
    try:
        with client(timeout) as http:
            response = http.request(method, f"{API}{path}", headers={"Authorization": f"Apikey {key}"}, **body)
    except httpx.TimeoutException as error:
        raise MediaError("Upload-Post took too long to answer. Check your account before you send it again.") from error
    except httpx.HTTPError as error:
        raise MediaError("Upload-Post could not be reached") from error
    if response.status_code in (401, 403):
        raise MediaError(f"Upload-Post did not accept the key: {reason(response)}")
    try:
        data = response.json()
    except ValueError:
        data = None
    if not response.is_success or not isinstance(data, dict) or data.get("success") is False:
        raise MediaError(f"Upload-Post refused: {reason(response)}")
    return data


def _moment(scheduled: str, timezone: str) -> str:
    try:
        zone = ZoneInfo(timezone or "UTC")
        moment = datetime.fromisoformat(scheduled)
    except (ValueError, ZoneInfoNotFoundError, OSError) as error:
        raise MediaError("The date or the time zone is not valid") from error
    if moment.tzinfo:  # Upload-Post reads the date in `timezone`, so an offset would be ambiguous
        moment = moment.astimezone(zone).replace(tzinfo=None)
    if moment.replace(tzinfo=zone) <= datetime.now(zone):
        raise MediaError("Choose a time in the future")
    return moment.isoformat(timespec="seconds")


def _mime(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


@router.get("/api/social/user")
def social_user(x_upload_post_key: Annotated[str, Header()] = "") -> dict:
    return {"profiles": profiles(x_upload_post_key)}
