"""Optional copies in S3. Without a bucket in the environment nothing is ever uploaded.

AWS_S3_BUCKET is a private backup of finished clips. AWS_S3_PUBLIC_BUCKET is a gallery anyone can read; a video goes
there only when the user asked for it. Credentials come from the usual AWS variables or profile.
"""

import json
import logging
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from ..media import MediaError
from .common import IMAGE_LIMIT, cloud

CACHE_SECONDS = 300
GALLERY_LIMIT = 200

log = logging.getLogger(__name__)
_lock = threading.Lock()
_cache: tuple[float, str, list["Shared"]] | None = None


class Shared(BaseModel):
    """What the public gallery knows about a video. Read back from the bucket, so every field is checked again."""

    video_id: str
    title: str = ""
    caption: str = ""
    hashtags: list[str] = []
    full_narration: str = ""
    language: str = "en"
    duration: float = 0
    product_name: str = ""
    product_url: str = ""
    video_url: str = ""
    actor_url: str = ""
    created_at: str = ""


def public_bucket() -> str | None:
    return os.environ.get("AWS_S3_PUBLIC_BUCKET", "").strip() or None


def private_bucket() -> str | None:
    return os.environ.get("AWS_S3_BUCKET", "").strip() or None


def _region() -> str:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "eu-west-3"


def _base(bucket: str) -> str:
    return f"https://{bucket}.s3.{_region()}.amazonaws.com"


def _s3():
    config = cloud("botocore.config").Config(
        signature_version="s3v4", connect_timeout=10, read_timeout=60, retries={"max_attempts": 3}
    )
    return cloud("boto3").client("s3", region_name=_region(), config=config)


def _explain(error: Exception) -> str:
    code = getattr(error, "response", {}).get("Error", {}).get("Code")
    return str(code or type(error).__name__)


def _errors() -> tuple[type[Exception], ...]:
    return (
        cloud("botocore.exceptions").BotoCoreError,
        cloud("botocore.exceptions").ClientError,
        cloud("boto3.exceptions").Boto3Error,
    )


def backup(files: list[Path], prefix: str) -> int:
    """Copy finished files to the private bucket. Returns how many were copied: none when no bucket is set."""
    bucket = private_bucket()
    if not bucket:
        return 0
    s3 = _s3()
    try:
        for path in files:
            s3.upload_file(str(path), bucket, f"{prefix}/{path.name}")
    except _errors() as error:
        raise MediaError(f"The S3 backup failed: {_explain(error)}") from error
    return len(files)


def share(video: Path, actor: Path, details: Shared) -> Shared:
    """Put a video in the public gallery."""
    global _cache
    bucket = public_bucket()
    if not bucket:
        raise MediaError("No public bucket is set. Set AWS_S3_PUBLIC_BUCKET on the server to share videos.")
    folder = f"videos/{details.video_id}"
    entry = details.model_copy(
        update={
            "video_url": f"{_base(bucket)}/{folder}/video.mp4",
            "actor_url": f"{_base(bucket)}/{folder}/actor.jpg",
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    )
    s3 = _s3()
    try:
        s3.upload_file(str(video), bucket, f"{folder}/video.mp4", ExtraArgs={"ContentType": "video/mp4"})
        s3.upload_file(str(actor), bucket, f"{folder}/actor.jpg", ExtraArgs={"ContentType": "image/jpeg"})
        s3.put_object(
            Bucket=bucket, Key=f"{folder}/metadata.json", Body=entry.model_dump_json().encode(),
            ContentType="application/json",
        )  # fmt: skip
    except _errors() as error:
        raise MediaError(f"The video could not be shared: {_explain(error)}") from error
    with _lock:
        _cache = None
    return entry


def shared_videos() -> list[Shared]:
    """The newest videos of the public gallery."""
    global _cache
    bucket = public_bucket()
    if not bucket:
        return []
    with _lock:
        if _cache and _cache[1] == bucket and time.monotonic() - _cache[0] < CACHE_SECONDS:
            return _cache[2]
        s3 = _s3()
        try:
            found = [
                item
                for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="videos/")
                for item in page.get("Contents", [])
                if item["Key"].endswith("/metadata.json")
            ]
            found.sort(key=lambda item: item["LastModified"], reverse=True)
            videos = [video for item in found[:GALLERY_LIMIT] if (video := _read(s3, bucket, item["Key"]))]
        except _errors() as error:
            raise MediaError(f"The public bucket could not be read: {_explain(error)}") from error
        _cache = (time.monotonic(), bucket, videos)
        return videos


def shared_video(video_id: str) -> Shared:
    for video in shared_videos():
        if video.video_id == video_id:
            return video
    raise HTTPException(404, "No such video in the gallery")


def _read(s3, bucket: str, key: str) -> Shared | None:
    body = s3.get_object(Bucket=bucket, Key=key)["Body"].read(200_000)
    try:
        return Shared.model_validate(json.loads(body) | {"video_id": key.split("/")[-2]})
    except (ValueError, TypeError, ValidationError):
        log.warning("Skipping unreadable gallery entry %s", key)
        return None


def public_actors() -> list[dict]:
    """Actor pictures that were put in the public bucket under avatars/, newest first."""
    bucket = public_bucket()
    if not bucket:
        return []
    try:
        found = [
            item
            for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="avatars/")
            for item in page.get("Contents", [])
            if item["Key"].lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
        ]
    except _errors() as error:
        raise MediaError(f"The public bucket could not be read: {_explain(error)}") from error
    found.sort(key=lambda item: item["LastModified"], reverse=True)
    return [{"url": f"{_base(bucket)}/{item['Key']}", "description": ""} for item in found[:GALLERY_LIMIT]]


def public_actor(url: str) -> bytes:
    """An actor picture named by its public URL. Read through the S3 API, so the URL is never fetched."""
    bucket = public_bucket()
    prefix = f"{_base(bucket)}/avatars/" if bucket else None
    if not prefix or not url.startswith(prefix):
        raise MediaError("Choose an actor from the list, or upload a picture")
    try:
        answer = _s3().get_object(Bucket=bucket, Key="avatars/" + url.removeprefix(prefix))
        return answer["Body"].read(IMAGE_LIMIT + 1)
    except _errors() as error:
        raise MediaError(f"The actor picture could not be read: {_explain(error)}") from error
