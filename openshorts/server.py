"""The HTTP API and the web app, on one port."""

import asyncio
import contextlib
import logging
import re
import shutil
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import captions, doctor, ingest, llm, reframe
from .config import FONTS_DIR, PACKAGE_DIR, settings
from .dub import TARGETS
from .extras import publish, thumbnails, ugc
from .media import MediaError
from .moments import LANGUAGES
from .pipeline import Options
from .studio import MEDIA_SUFFIXES, NotFound, Studio
from .transcript import sentences

log = logging.getLogger(__name__)
WEB_DIR = PACKAGE_DIR / "web"


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI):
    app.state.studio = Studio()

    async def expire() -> None:
        while settings.retention_hours:
            await run_in_threadpool(app.state.studio.expire, settings.retention_hours)
            await asyncio.sleep(600)

    task = asyncio.create_task(expire())
    yield
    task.cancel()
    app.state.studio.close()


app = FastAPI(
    title="OpenShorts",
    version=version("openshorts"),
    lifespan=_lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.middleware("http")
async def _only_from_here(request: Request, call_next):
    """There is no login, so the browser's word about who is asking is what protects the API.

    The Host check stops DNS rebinding: a hostile page cannot point its own name at 127.0.0.1. The Origin check stops
    a page on another site from posting forms to it.
    """
    allowed = settings.allowed_hosts
    host = _hostname(request.headers.get("host", ""))
    if "*" not in allowed and host not in allowed:
        return JSONResponse(
            {"detail": f"This server does not answer to the name {host!r}. Add it to OPENSHORTS_ALLOWED_HOSTS."}, 403
        )
    origin = request.headers.get("origin")
    if origin and request.method not in ("GET", "HEAD", "OPTIONS"):
        origin_host = _hostname(urlsplit(origin).netloc)
        if origin_host != host and origin_host not in allowed:
            return JSONResponse({"detail": "Requests from other websites are not accepted"}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def _hostname(netloc: str) -> str:
    return re.sub(r":\d+$", "", netloc).lower()


def _error(status: int):
    def handler(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status)

    return handler


app.add_exception_handler(NotFound, _error(404))
app.add_exception_handler(ValueError, _error(400))
app.add_exception_handler(MediaError, _error(400))
app.add_exception_handler(llm.LLMUnavailable, _error(503))


def _studio(request: Request) -> Studio:
    return request.app.state.studio


# --- Projects ---------------------------------------------------------------------------------------------------------


@app.get("/api/system")
def system() -> dict:
    """What works on this machine, and the choices the interface offers."""
    return doctor.report() | {
        "styles": [
            {
                "id": name, "label": s.label, "font": s.font, "weight": s.weight, "size": s.size, "color": s.color,
                "active": s.active, "box": s.box, "ahead": s.ahead, "stroke": s.stroke, "upper": s.upper, "plate": s.plate,
            }
            for name, s in captions.STYLES.items()
        ] + [{"id": "none", "label": "None"}],
        "layouts": list(reframe.LAYOUTS),
        "dub_languages": TARGETS,
        "languages": LANGUAGES,
        "max_upload_mb": settings.max_upload_mb,
        "retention_hours": settings.retention_hours,
    }  # fmt: skip


@app.get("/api/projects")
def list_projects(request: Request) -> list[dict]:
    return _studio(request).list()


@app.post("/api/projects", status_code=201)
async def create_project(
    request: Request,
    file: Annotated[UploadFile | None, File()] = None,
    url: Annotated[str, Form()] = "",
    count: Annotated[int, Form(ge=0, le=30)] = 0,
    min_length: Annotated[float, Form(ge=3, le=300)] = 15,
    max_length: Annotated[float, Form(ge=5, le=600)] = 60,
    topic: Annotated[str, Form(max_length=300)] = "",
    language: Annotated[str, Form(max_length=8)] = "",
    layout: Annotated[str, Form()] = "auto",
    style: Annotated[str, Form()] = "marker",
    hooks: Annotated[bool, Form()] = True,
    keep_pauses: Annotated[bool, Form()] = False,
    use_llm: Annotated[bool, Form()] = True,
) -> dict:
    if bool(url.strip()) == bool(file):
        raise ValueError("Send either a file or a link")
    if min_length >= max_length:
        raise ValueError("The shortest clip must be shorter than the longest")
    if layout not in reframe.LAYOUTS or style not in captions.STYLE_NAMES:
        raise ValueError("Unknown layout or caption style")
    if language and language not in LANGUAGES:
        raise ValueError("Unknown language")
    options = Options(
        count, min_length, max_length, topic.strip(), language, layout, style, hooks, keep_pauses, use_llm
    )
    studio = _studio(request)
    if file is None:
        project_id = studio.create(options, url=ingest.check_url(url))
        studio.start(project_id)
        return studio.get(project_id)

    # Only the suffix of the client's file name is used, and only a known one.
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in MEDIA_SUFFIXES - {".jpg", ".srt"}:
        raise ValueError("Send a video file: MP4, MOV, MKV, WebM, M4V or AVI")
    if file.size and file.size > settings.max_upload_mb * 1_000_000:
        raise HTTPException(413, f"The file is larger than {settings.max_upload_mb / 1000:g} GB")
    project_id = studio.create(options, title=Path(file.filename).stem[:200])
    source = studio.folder(project_id) / f"source{suffix}"
    try:
        await run_in_threadpool(_store, file, source)
    except OSError as error:
        studio.delete(project_id)
        raise HTTPException(507, "The disk is full") from error
    studio.start(project_id, source)
    return studio.get(project_id)


def _store(file: UploadFile, target: Path) -> None:
    with target.open("wb") as out:
        shutil.copyfileobj(file.file, out, 1024 * 1024)


@app.get("/api/projects/{project_id}")
def get_project(request: Request, project_id: str) -> dict:
    return _studio(request).get(project_id)


@app.delete("/api/projects/{project_id}", status_code=204)
def delete_project(request: Request, project_id: str) -> None:
    _studio(request).delete(project_id)


@app.post("/api/projects/{project_id}/cancel", status_code=204)
def cancel_project(request: Request, project_id: str) -> None:
    _studio(request).cancel(project_id)


@app.post("/api/projects/{project_id}/retry", status_code=204)
def retry_project(request: Request, project_id: str) -> None:
    _studio(request).retry(project_id)


@app.get("/api/projects/{project_id}/transcript")
def get_transcript(request: Request, project_id: str) -> dict:
    """Words as [text, start, end], and the index of the first word of every sentence."""
    transcript = _studio(request).transcript(project_id)
    return transcript.to_dict() | {"sentences": [s.first for s in sentences(transcript.words)]}


class WordFixes(BaseModel):
    words: dict[int, Annotated[str, Field(min_length=1, max_length=80)]]


@app.patch("/api/projects/{project_id}/transcript", status_code=204)
def fix_transcript(request: Request, project_id: str, body: WordFixes) -> None:
    _studio(request).fix_words(project_id, body.words)


# --- Clips ------------------------------------------------------------------------------------------------------------


class NewClip(BaseModel):
    start: float
    end: float


class DubChoice(BaseModel):
    language: str
    voice: Literal["female", "male"] = "female"


class ClipChanges(BaseModel):
    model_config = {"extra": "forbid"}

    start: float | None = None
    end: float | None = None
    layout: str | None = None
    style: str | None = None
    hook: Annotated[str, Field(max_length=120)] | None = None
    keep_pauses: bool | None = None
    cuts: Annotated[list[tuple[float, float]], Field(max_length=500)] | None = None
    dub: DubChoice | None = None
    title: Annotated[str, Field(max_length=200)] | None = None
    description: Annotated[str, Field(max_length=5000)] | None = None
    hashtags: Annotated[list[str], Field(max_length=30)] | None = None


@app.post("/api/projects/{project_id}/clips", status_code=201)
def add_clip(request: Request, project_id: str, body: NewClip) -> dict:
    return {"id": _studio(request).add_clip(project_id, body.start, body.end)}


@app.patch("/api/projects/{project_id}/clips/{clip_id}")
def edit_clip(request: Request, project_id: str, clip_id: str, body: ClipChanges) -> dict:
    """Send only what changes. `dub: null` goes back to the original voice."""
    changes = body.model_dump(exclude_unset=True, mode="json")
    if any(value is None for key, value in changes.items() if key != "dub"):
        raise ValueError("Only dub can be null")
    _studio(request).edit_clip(project_id, clip_id, changes)
    return _studio(request).get(project_id)


@app.get("/api/projects/{project_id}/clips/{clip_id}/captions")
def get_captions(request: Request, project_id: str, clip_id: str) -> dict:
    return _studio(request).captions(project_id, clip_id)


@app.post("/api/projects/{project_id}/clips/{clip_id}/render", status_code=204)
def render_clip(request: Request, project_id: str, clip_id: str) -> None:
    _studio(request).render_clip(project_id, clip_id)


@app.delete("/api/projects/{project_id}/clips/{clip_id}", status_code=204)
def delete_clip(request: Request, project_id: str, clip_id: str) -> None:
    _studio(request).delete_clip(project_id, clip_id)


class Post(BaseModel):
    user: str
    platforms: list[Literal["tiktok", "instagram", "youtube"]] = Field(min_length=1)
    title: str = Field(max_length=200)
    description: str = Field("", max_length=5000)
    scheduled: str | None = None
    timezone: str = "UTC"


@app.post("/api/projects/{project_id}/clips/{clip_id}/publish")
def publish_clip(
    request: Request, project_id: str, clip_id: str, body: Post, x_upload_post_key: Annotated[str, Header()]
) -> dict:
    video, _ = _studio(request).clip_file(project_id, clip_id)
    return publish.send(
        video, key=x_upload_post_key, user=body.user, platforms=list(body.platforms), title=body.title,
        description=body.description, scheduled=body.scheduled, timezone=body.timezone,
    )  # fmt: skip


@app.get("/media/{project_id}/{name:path}")
def project_file(request: Request, project_id: str, name: str, download: str = "") -> FileResponse:
    path = _studio(request).file(project_id, name)
    filename = re.sub(r"[^\w\- ]", "", download).strip()[:80]
    return FileResponse(path, filename=f"{filename}{path.suffix}" if filename else None)


# --- Optional tools and the web app -----------------------------------------------------------------------------------

app.include_router(publish.router)
app.include_router(ugc.router)
app.include_router(thumbnails.router)
app.mount("/fonts", StaticFiles(directory=FONTS_DIR))


@app.get("/api/{path:path}", include_in_schema=False)
def unknown_api(path: str) -> None:
    raise HTTPException(404, "No such endpoint")


if (WEB_DIR / "index.html").exists():

    @app.get("/", include_in_schema=False)
    def web_app() -> FileResponse:
        # The page names the current script files, so it must not be kept past an update. The scripts themselves may be.
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=WEB_DIR))
else:

    @app.get("/", include_in_schema=False)
    def no_web_app() -> JSONResponse:
        return JSONResponse(
            {
                "detail": "The web app is not built. Run: cd dashboard && npm ci && npm run build. The API is at /api/docs."
            },
            404,
        )
