"""AI Shorts: a product page or description, scripts, and a video with an AI-generated presenter.

Every video has a folder in settings.home/ugc. job.json says what was asked and what came out, never a key, so finished
videos outlive the server and a failed one can continue from the files it already paid for.
"""

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import settings
from ..media import MediaError
from . import gallery, publish, storage, ugc_video
from .common import KEYS, inside, is_id, key, new_id, read_image, save_jpeg, uploaded_image, write_json
from .ugc_script import Script, analyze, research, scrape, write_scripts

MAX_ACTIVE = 10
MAX_LISTED = 200

log = logging.getLogger(__name__)
router = APIRouter()
router.include_router(gallery.router)

FalKey = Annotated[str, Header(alias="X-Fal-Key")]
ElevenLabsKey = Annotated[str, Header(alias="X-ElevenLabs-Key")]
GeminiKey = Annotated[str, Header(alias="X-Gemini-Key")]
Mode = Literal["lowcost", "premium"]

_lock = threading.Lock()
_active: dict[str, dict] = {}  # jobs waiting or running; everything else is read from disk
_slots = threading.Semaphore(settings.jobs)


def _root() -> Path:
    return settings.home / "ugc"


def _actors() -> Path:
    return _root() / "actors"


# --- Setup ------------------------------------------------------------------------------------------------------------


@router.get("/api/extras")
def available() -> dict:
    """Which keys the server has itself, so the browser does not ask for them, and whether videos can be shared."""

    def has(name: str) -> bool:
        try:
            return bool(key(name, ""))
        except MediaError:
            return False

    return {"keys": {name: has(name) for name in KEYS}, "gallery": storage.public_bucket() is not None}


@router.get("/api/saasshorts/voices")
def voices(elevenlabs: ElevenLabsKey = "") -> dict:
    return {"voices": ugc_video.voices(key("elevenlabs", elevenlabs))}


@router.get("/api/saasshorts/estimate")
def estimate(
    characters: Annotated[int, Field(ge=0, le=1500)], mode: Mode = "lowcost", broll: Annotated[int, Field(ge=0, le=2)] = 2,
    new_actor: bool = False,
) -> dict:  # fmt: skip
    return ugc_video.estimate(characters=characters, broll=broll, mode=mode, new_actor=new_actor)


# --- Scripts ----------------------------------------------------------------------------------------------------------


class AnalyzeRequest(BaseModel):
    url: Annotated[str, Field(max_length=2000)] = ""
    description: Annotated[str, Field(max_length=4000)] = ""
    num_scripts: Annotated[int, Field(ge=1, le=5)] = 3
    style: Literal["ugc", "educational", "shock", "story", "comparison"] = "ugc"
    language: Literal["en", "es"] = "en"
    actor_gender: Literal["female", "male", "any"] = "any"


@router.post("/api/saasshorts/analyze")
def analyze_product(body: AnalyzeRequest, gemini: GeminiKey = "") -> dict:
    url, description = body.url.strip(), body.description.strip()
    if not url and not description:
        raise MediaError("Give a link or a description of the product")
    api_key = key("gemini", gemini)
    page, web = "", None
    if url:
        page = scrape(url if "://" in url else f"https://{url}")
        web = research(url, api_key)
    analysis = analyze(description, page, web["summary"] if web else "", api_key)
    scripts = write_scripts(
        analysis, api_key, count=body.num_scripts, style=body.style, language=body.language, gender=body.actor_gender
    )
    return {"analysis": analysis.model_dump(), "scripts": [s.model_dump() for s in scripts], "web_research": web}


# --- Actors -----------------------------------------------------------------------------------------------------------


class ActorRequest(BaseModel):
    actor_description: Annotated[str, Field(min_length=3, max_length=600)]
    num_options: Annotated[int, Field(ge=1, le=4)] = 3
    product_description: Annotated[str, Field(max_length=300)] = ""


def _keep_actor(image, description: str) -> str:
    _actors().mkdir(parents=True, exist_ok=True)
    name = new_id()
    save_jpeg(image, _actors() / f"{name}.jpg")
    write_json(_actors() / f"{name}.json", {"description": description})
    return f"/videos/actors/{name}.jpg"


@router.post("/api/saasshorts/actor-upload")
def actor_upload(file: Annotated[UploadFile, File()]) -> dict:
    return {"url": _keep_actor(uploaded_image(file), "Your picture")}


@router.post("/api/saasshorts/actor-options")
def actor_options(body: ActorRequest, fal: FalKey = "") -> dict:
    """New actor pictures. They stay on this machine. `failed` counts the ones fal.ai did not deliver."""
    fal_key = key("fal", fal)

    def make(_: int) -> str | MediaError:
        try:
            picture = ugc_video.actor_picture(body.actor_description, fal_key, body.product_description)
        except MediaError as error:
            return error
        return _keep_actor(picture, body.actor_description)

    with ThreadPoolExecutor(body.num_options) as pool:
        made = list(pool.map(make, range(body.num_options)))
    images = [item for item in made if isinstance(item, str)]
    if not images:
        raise made[0]
    return {"images": images, "failed": len(made) - len(images)}


@router.get("/api/saasshorts/actor-gallery")
def actor_gallery() -> dict:
    """Actors on this machine, then the ones in the public bucket. `problem` says why the bucket could not be read."""
    local = sorted(_actors().glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_LISTED]
    images = [
        {
            "url": f"/videos/actors/{path.name}",
            "description": (_read_json(path.with_suffix(".json")) or {}).get("description", ""),
        }
        for path in local
    ]
    try:
        return {"images": images + storage.public_actors(), "problem": None}
    except MediaError as error:
        return {"images": images, "problem": str(error)}


def _picked_actor(url: str):
    """The picture behind a selected actor: a file this server made, or an object of the public bucket."""
    if match := re.fullmatch(r"/videos/actors/([0-9a-f]{32})\.jpg", url):
        return read_image(inside(_actors(), f"{match[1]}.jpg").read_bytes())
    return read_image(storage.public_actor(url))


# --- Videos -----------------------------------------------------------------------------------------------------------


class GenerateRequest(BaseModel):
    """To try a failed video again send only `retry_job_id`: it continues with what was asked the first time."""

    script: Script | None = None
    voice_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9]{8,64}$")] | None = None
    actor_description: Annotated[str, Field(max_length=600)] = ""
    selected_actor_url: Annotated[str, Field(max_length=2000)] = ""
    video_mode: Mode = "lowcost"
    share_to_gallery: bool = False
    product_name: Annotated[str, Field(max_length=200)] = ""
    product_url: Annotated[str, Field(max_length=2000)] = ""
    retry_job_id: str = ""


@router.post("/api/saasshorts/generate", status_code=202)
def generate(body: GenerateRequest, fal: FalKey = "", elevenlabs: ElevenLabsKey = "") -> dict:
    keys = {"fal_key": key("fal", fal), "elevenlabs_key": key("elevenlabs", elevenlabs)}
    if body.retry_job_id:
        job = _job(body.retry_job_id)
        if job["status"] != "failed":
            raise HTTPException(409, "Only a failed video can be tried again")
        job |= {"status": "processing", "stage": "assets", "error": None, "logs": ["Trying again"]}
    else:
        if not body.script or not body.script.narration():
            raise MediaError("The script has no text to speak")
        if not body.voice_id:
            raise MediaError("Choose a voice")
        if body.share_to_gallery and not storage.public_bucket():
            raise MediaError("No public bucket is set. Set AWS_S3_PUBLIC_BUCKET on the server to share videos.")
        job = {
            "id": new_id(), "created": time.time(), "status": "processing", "stage": "assets", "error": None,
            "logs": ["Waiting to start"], "result": None, "request": body.model_dump(exclude={"retry_job_id"}),
        }  # fmt: skip
    actor = None
    if not body.retry_job_id and body.selected_actor_url:
        actor = _picked_actor(body.selected_actor_url)

    folder = _root() / job["id"]
    with _lock:
        if job["id"] in _active:
            raise HTTPException(409, "This video is already being made")
        if len(_active) >= MAX_ACTIVE:
            raise HTTPException(429, "Too many videos are waiting. Try again when one is finished.")
        _active[job["id"]] = job
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if actor:
            save_jpeg(actor, folder / "actor.jpg")
        write_json(folder / "job.json", job)
    except OSError:
        with _lock:
            del _active[job["id"]]
        raise
    # A daemon thread, so that stopping the server does not wait for a provider.
    threading.Thread(target=_run, args=(job, folder, keys), daemon=True, name=f"ugc-{job['id'][:8]}").start()
    return {"job_id": job["id"], "status": "processing"}


def _run(job: dict, folder: Path, keys: dict[str, str]) -> None:
    def report(stage: str, message: str) -> None:
        with _lock:
            job["stage"] = stage
            job["logs"].append(message)

    end: dict = {"status": "failed", "error": "Something went wrong. The server log has the details."}
    try:
        with _slots:
            request = GenerateRequest.model_validate(job["request"])
            made = ugc_video.make(
                folder, request.script, voice_id=request.voice_id, actor_description=request.actor_description,
                mode=request.video_mode, new_actor=not request.selected_actor_url, report=report, **keys,
            )  # fmt: skip
            result = made | {
                "video_url": f"/videos/ugc/{job['id']}/video.mp4", "actor_url": f"/videos/ugc/{job['id']}/actor.jpg",
                "script": request.script.model_dump(), "gallery_video_id": None,
            }  # fmt: skip
            if request.share_to_gallery:
                try:
                    result["gallery_video_id"] = _share(job["id"], folder, request, made["duration"])
                    report("compose", "Shared in the public gallery")
                except MediaError as error:  # the video itself is fine
                    report("compose", str(error))
        end = {"status": "completed", "error": None, "result": result}
    except MediaError as error:
        end["error"] = str(error)
    except Exception:
        log.exception("AI Shorts video %s failed", job["id"])
    finally:
        with _lock:
            job |= end
            job["logs"].append(job["error"] or "The video is ready")
            try:
                write_json(folder / "job.json", job)
            except OSError:
                log.exception("Could not save %s", folder / "job.json")
            _active.pop(job["id"], None)


def _share(job_id: str, folder: Path, request: GenerateRequest, seconds: float) -> str:
    script = request.script
    details = storage.Shared(
        video_id=job_id, title=script.title, caption=script.caption, hashtags=script.hashtags,
        full_narration=script.narration(), language=script.language, duration=seconds,
        product_name=request.product_name, product_url=request.product_url,
    )  # fmt: skip
    return storage.share(folder / "video.mp4", folder / "actor.jpg", details).video_id


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _job(job_id: str) -> dict:
    """A copy of a job, running or on disk."""
    if is_id(job_id):
        with _lock:
            if job := _active.get(job_id):
                return json.loads(json.dumps(job))
        if job := _read_json(_root() / job_id / "job.json"):
            if job["status"] == "processing":
                job |= {"status": "failed", "error": "The server stopped before this video was finished"}
            return job
    raise HTTPException(404, "No such video")


@router.get("/api/saasshorts/status/{job_id}")
def status(job_id: str) -> dict:
    job = _job(job_id)
    return {name: job[name] for name in ("status", "stage", "logs", "error", "result")}


@router.get("/api/saasshorts/videos")
def finished_videos() -> dict:
    """The finished videos on this machine, newest first."""
    jobs = [job for path in _root().glob("*/job.json") if (job := _read_json(path)) and job["status"] == "completed"]
    jobs.sort(key=lambda job: job["created"], reverse=True)
    return {
        "videos": [
            {
                "video_id": job["id"], "created": job["created"], "title": job["result"]["script"]["title"],
                "caption": job["result"]["script"]["caption"], "hashtags": job["result"]["script"]["hashtags"],
                "duration": job["result"]["duration"], "video_url": job["result"]["video_url"],
                "actor_url": job["result"]["actor_url"], "shared": bool(job["result"]["gallery_video_id"]),
            }
            for job in jobs[:MAX_LISTED]
        ]
    }  # fmt: skip


@router.get("/api/saasshorts/gallery")
def shared_videos(limit: Annotated[int, Field(ge=1, le=storage.GALLERY_LIMIT)] = 50) -> dict:
    """The videos in the public bucket. `configured` is false when there is none."""
    videos = [video.model_dump() for video in storage.shared_videos()[:limit]]
    return {"videos": videos, "total": len(videos), "configured": storage.public_bucket() is not None}


class PostRequest(BaseModel):
    job_id: str
    user_id: str
    platforms: Annotated[list[Literal["tiktok", "instagram", "youtube"]], Field(min_length=1)]
    title: Annotated[str, Field(max_length=200)] = ""
    description: Annotated[str, Field(max_length=5000)] = ""
    scheduled_date: str | None = None
    timezone: str = "UTC"


@router.post("/api/saasshorts/post")
def post(body: PostRequest, x_upload_post_key: Annotated[str, Header()] = "") -> dict:
    """Publish a finished video. It is always labelled as AI-generated."""
    job = _job(body.job_id)
    if job["status"] != "completed":
        raise MediaError("This video is not finished")
    script = job["result"]["script"]
    return publish.send(
        inside(_root() / job["id"], "video.mp4"), key=x_upload_post_key, user=body.user_id, platforms=body.platforms,
        title=body.title or script["title"], description=body.description or script["caption"],
        scheduled=body.scheduled_date, timezone=body.timezone, ai_generated=True,
    )  # fmt: skip


@router.get("/videos/ugc/{job_id}/{name}")
def video_file(job_id: str, name: Literal["video.mp4", "actor.jpg"]) -> FileResponse:
    if not is_id(job_id):
        raise HTTPException(404, "No such file")
    return FileResponse(inside(_root(), job_id, name))


@router.get("/videos/actors/{name}")
def actor_file(name: str) -> FileResponse:
    if not re.fullmatch(r"[0-9a-f]{32}\.jpg", name):
        raise HTTPException(404, "No such file")
    return FileResponse(inside(_actors(), name))
