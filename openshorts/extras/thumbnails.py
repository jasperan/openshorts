"""YouTube Studio: titles, a description with chapters, thumbnails, and publishing a video to YouTube.

Titles and descriptions are written by the local model. Only the thumbnail pictures need a Gemini key.
"""

import logging
import re
import shutil
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import ingest, llm, media
from ..config import settings
from ..media import MediaError
from ..transcript import Sentence, sentences, transcribe
from . import publish
from .common import check_public, gemini, inside, is_id, key, new_id, read_image, save_jpeg, uploaded_image

IMAGE_MODEL = "gemini-nano-banana-3"
MAX_SESSIONS = 20
MAX_UPLOADS = 50
TITLE_LIMIT = 100  # YouTube refuses longer titles
DESCRIPTION_LIMIT = 5000
PROMPT_CHARS = 40_000  # what fits in the local model's context with room for the answer
CHAPTER_SECONDS = 10  # YouTube ignores chapters when one is shorter
SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
STALE_SECONDS = 24 * 3600

log = logging.getLogger(__name__)
router = APIRouter()

Title = Annotated[str, Field(min_length=1, max_length=TITLE_LIMIT)]


@dataclass(slots=True)
class Session:
    id: str
    video: Path | None = None
    transcript: Future | None = None  # of (language, sentences)
    summary: str = ""
    titles: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)  # what the user asked to change


_lock = threading.Lock()
_sessions: OrderedDict[str, Session] = OrderedDict()
_uploads: OrderedDict[str, dict] = OrderedDict()
_transcribing = ThreadPoolExecutor(1, thread_name_prefix="thumbnails")


def _root() -> Path:
    return settings.home / "thumbnails"


# --- Sessions ---------------------------------------------------------------------------------------------------------


def _new_session() -> Session:
    """Start a session. The oldest ones are forgotten and lose their copy of the video, never their thumbnails."""
    session = Session(new_id())
    (_root() / session.id).mkdir(parents=True)
    with _lock:
        _sessions[session.id] = session
        idle = [s for s in _sessions.values() if s is not session and (not s.transcript or s.transcript.done())]
        for old in idle[: max(0, len(_sessions) - MAX_SESSIONS)]:
            del _sessions[old.id]
            if old.video:
                old.video.unlink(missing_ok=True)
        for path in _root().glob("*/source.*"):  # left by a server that was stopped
            if path.parent.name not in _sessions and time.time() - path.stat().st_mtime > STALE_SECONDS:
                path.unlink(missing_ok=True)
    return session


def _session(session_id: str) -> Session:
    with _lock:
        if session := _sessions.get(session_id):
            _sessions.move_to_end(session_id)
            return session
    raise HTTPException(404, "This session has ended. Start a new project.")


def _start(file: UploadFile | None, url: str) -> Session:
    """Store the video and start transcribing it."""
    if bool(file) == bool(url.strip()):
        raise MediaError("Send either a file or a link")
    if url.strip():
        check_public(ingest.check_url(url))
        session = _new_session()
    else:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in SUFFIXES:
            raise MediaError("Send a video file: MP4, MOV, MKV, WebM, M4V or AVI")
        if file.size and file.size > settings.max_upload_mb * 1_000_000:
            raise HTTPException(413, f"The file is larger than {settings.max_upload_mb / 1000:g} GB")
        session = _new_session()
        target = _root() / session.id / f"source{suffix}"
        try:
            with target.open("wb") as out:
                shutil.copyfileobj(file.file, out, 1024 * 1024)
        except OSError as error:
            target.unlink(missing_ok=True)
            raise HTTPException(507, "The disk is full") from error
        session.video = target
    session.transcript = _transcribing.submit(_transcribe, session, url.strip())
    return session


def _transcribe(session: Session, url: str) -> tuple[str, list[Sentence]]:
    if url:
        session.video, _ = ingest.download(url, _root() / session.id)
    info = media.probe(session.video)
    transcript = transcribe(session.video, info.duration) if info.has_audio else None
    if not transcript or not transcript.words:
        raise MediaError("No speech was found in this video. Titles are written from what is said.")
    return transcript.language, sentences(transcript.words)


def _spoken(session: Session) -> tuple[str, list[Sentence]]:
    if not session.transcript:
        raise MediaError("This session has no video")
    return session.transcript.result()


@router.post("/api/thumbnail/upload")
def upload(file: Annotated[UploadFile | None, File()] = None, url: Annotated[str, Form(max_length=2000)] = "") -> dict:
    """Send the video ahead, so it is transcribed while the user reads the page."""
    return {"session_id": _start(file, url).id}


# --- Titles and description -------------------------------------------------------------------------------------------


def _lines(spoken: list[Sentence]) -> list[tuple[int, Sentence]]:
    """Numbered sentences for a prompt. A long talk is thinned out evenly instead of losing its end."""
    numbered = list(enumerate(spoken))
    size = sum(len(s.text) + 16 for s in spoken)
    step = -(-size // PROMPT_CHARS)
    return numbered[:: max(1, step)]


def _clock(seconds: float) -> str:
    minutes, second = divmod(int(seconds), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02d}:{second:02d}" if hours else f"{minute}:{second:02d}"


TITLES = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 10}


def _usable(titles: list[str]) -> list[str]:
    clean = list(dict.fromkeys(t.strip().strip('"') for t in titles))
    clean = [t for t in clean if 0 < len(t) <= TITLE_LIMIT]
    if not clean:
        raise llm.LLMUnavailable("The model returned no usable title. Try again.")
    return clean


@router.post("/api/thumbnail/analyze")
def analyze(
    file: Annotated[UploadFile | None, File()] = None,
    url: Annotated[str, Form(max_length=2000)] = "",
    session_id: Annotated[str, Form()] = "",
) -> dict:
    """Suggest titles from what is said in the video. Waits for the transcript."""
    session = _session(session_id) if session_id else _start(file, url)
    language, spoken = _spoken(session)
    text = " ".join(s.text for _, s in _lines(spoken))
    answer = llm.ask(
        f"""Write 10 YouTube titles for the video with this transcript, a summary, and your two favourites.

- Titles are in the language of the transcript ({language}) and have at most 70 characters.
- Every title promises only what the video delivers. Be specific: name the subject, the result or the number.
- Vary the form: a question, a how-to, a claim, a story.
- summary: 2 or 3 sentences about the content.
- recommended: the index (from 0) of your best and second best title, each with one short reason.

TRANSCRIPT
{text}""",
        {
            "type": "object",
            "properties": {
                "titles": TITLES,
                "summary": {"type": "string"},
                "recommended": {
                    "type": "array", "maxItems": 2,
                    "items": {
                        "type": "object",
                        "properties": {"index": {"type": "integer"}, "reason": {"type": "string"}},
                        "required": ["index", "reason"],
                    },
                },
            },
            "required": ["titles", "summary", "recommended"],
        },
        temperature=0.7,
    )  # fmt: skip
    session.titles, session.summary = _usable(answer["titles"]), answer["summary"]
    place = {title: i for i, title in enumerate(session.titles)}
    recommended = {}
    for pick in answer["recommended"]:  # the index is into the raw list, before unusable titles were dropped
        if 0 <= pick["index"] < len(answer["titles"]):
            title = answer["titles"][pick["index"]].strip().strip('"')
            if title in place:
                recommended.setdefault(place[title], pick["reason"])
    return {
        "session_id": session.id, "titles": session.titles, "context": session.summary, "language": language,
        "recommended": [{"index": index, "reason": reason} for index, reason in recommended.items()],
    }  # fmt: skip


class TitlesRequest(BaseModel):
    session_id: str = ""
    message: Annotated[str, Field(max_length=1000)] = ""
    title: Annotated[str, Field(max_length=TITLE_LIMIT)] = ""


@router.post("/api/thumbnail/titles")
def titles(body: TitlesRequest) -> dict:
    """Change the suggestions with `message`, or start without a video from the user's own `title`."""
    if body.title.strip():
        session = _session(body.session_id) if body.session_id else _new_session()
        session.titles = [body.title.strip()]
        return {"session_id": session.id, "titles": session.titles}
    session, message = _session(body.session_id), body.message.strip()
    if not message:
        raise MediaError("Say what to change")
    wishes = "\n".join(f"- {text}" for text in [*session.requests[-5:], message])
    answer = llm.ask(
        f"""Rewrite these YouTube titles as the user asks. Write 8 titles.

- Follow the latest request first, then the earlier ones.
- Keep the language of the current titles unless the user asks for another. At most 70 characters each.
- Every title promises only what the video delivers.

THE VIDEO
{session.summary or "No summary."}

CURRENT TITLES
{chr(10).join(session.titles)}

REQUESTS, OLDEST FIRST
{wishes}""",
        {"type": "object", "properties": {"titles": TITLES}, "required": ["titles"]},
        temperature=0.7,
    )
    session.titles = _usable(answer["titles"])
    session.requests = [*session.requests[-5:], message]
    return {"session_id": session.id, "titles": session.titles}


class DescribeRequest(BaseModel):
    session_id: str
    title: Title


@router.post("/api/thumbnail/describe")
def describe(body: DescribeRequest) -> dict:
    """A description with chapters. The model picks sentences; their times come from the transcript."""
    language, spoken = _spoken(_session(body.session_id))
    lines = "\n".join(f"[{i}] {_clock(s.start)} {s.text}" for i, s in _lines(spoken))
    answer = llm.ask(
        f"""Write a YouTube description for this video, in the language of the transcript ({language}).

- text: 2 or 3 short paragraphs that say what the viewer will learn or see. No greeting, no hashtags, no times.
- chapters: 3 to 12 chapters. line is the number in brackets of the sentence that opens the chapter. Titles are short.
- hashtags: 3 to 6 single words that fit the content.

TITLE: {body.title}

TRANSCRIPT
{lines}""",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "chapters": {
                    "type": "array", "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {"line": {"type": "integer"}, "title": {"type": "string"}},
                        "required": ["line", "title"],
                    },
                },
                "hashtags": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
            },
            "required": ["text", "chapters", "hashtags"],
        },
        temperature=0.4,
    )  # fmt: skip
    chapters = _chapters([(c["line"], c["title"]) for c in answer["chapters"]], spoken)
    tags = " ".join(f"#{word}" for tag in answer["hashtags"] if (word := re.sub(r"\W", "", tag)))
    parts = [answer["text"].strip(), "\n".join(chapters), tags]
    return {"description": "\n\n".join(part for part in parts if part)[:DESCRIPTION_LIMIT]}


def _chapters(picked: list[tuple[int, str]], spoken: list[Sentence]) -> list[str]:
    """Lines YouTube accepts as chapters: the first at 0:00, at least three, each ten seconds long. Otherwise none."""
    result: list[tuple[float, str]] = []
    for line, title in sorted(picked):
        if not 0 <= line < len(spoken) or not title.strip():
            continue
        start = spoken[line].start if result else 0.0
        if not result or start - result[-1][0] >= CHAPTER_SECONDS:
            result.append((start, " ".join(title.split())))
    if result and spoken[-1].end - result[-1][0] < CHAPTER_SECONDS:
        result.pop()
    return [f"{_clock(start)} {title}" for start, title in result] if len(result) >= 3 else []


# --- Thumbnails -------------------------------------------------------------------------------------------------------


@router.post("/api/thumbnail/generate")
def generate(
    session_id: Annotated[str, Form()],
    title: Annotated[Title, Form()],
    extra_prompt: Annotated[str, Form(max_length=1000)] = "",
    count: Annotated[int, Form(ge=1, le=4)] = 3,
    face: Annotated[UploadFile | None, File()] = None,
    background: Annotated[UploadFile | None, File()] = None,
    x_gemini_key: Annotated[str, Header()] = "",
) -> dict:
    """Thumbnail pictures from Gemini. `failed` counts the ones it did not deliver."""
    session, api_key = _session(session_id), key("gemini", x_gemini_key)
    contents = [uploaded_image(file) for file in (face, background) if file]
    contents.append(_thumbnail_prompt(title, session.summary, extra_prompt.strip(), bool(face), bool(background)))

    def make(_: int) -> str | MediaError:
        try:
            answer = gemini(
                api_key, IMAGE_MODEL, contents, response_modalities=["TEXT", "IMAGE"],
                image_config={"aspect_ratio": "16:9", "image_size": "2K"},
            )  # fmt: skip
            picture = next((p.inline_data.data for p in answer.parts or [] if p.inline_data), None)
            if not picture:
                raise MediaError("Gemini returned no picture. Change the instructions and try again.")
            name = f"{new_id()}.jpg"
            save_jpeg(read_image(picture), _root() / session.id / name)
        except MediaError as error:
            return error
        return f"/thumbnails/{session.id}/{name}"

    with ThreadPoolExecutor(count) as pool:
        made = list(pool.map(make, range(count)))
    thumbnails = [item for item in made if isinstance(item, str)]
    if not thumbnails:
        raise made[0]
    return {"thumbnails": thumbnails, "failed": len(made) - len(thumbnails)}


def _thumbnail_prompt(title: str, summary: str, extra: str, face: bool, background: bool) -> str:
    lines = [
        "Make a YouTube thumbnail.",
        f"The title shown under it: {title}",
        f"What the video is about: {summary}" if summary else "",
        "Put 1 to 5 words on it, in the language of the title. They add to the title and do not repeat it.",
        "The words are large, bold and high in contrast, so they can be read on a phone.",
        "One clear subject, a simple background, no small text, no watermark, no logo of YouTube.",
        "The first picture shows the person to feature. Keep their face recognisable." if face else "",
        f"Use the {'second' if face else 'first'} picture as the background." if background else "",
        f"Instructions from the user, which come first: {extra}" if extra else "",
    ]
    return "\n".join(line for line in lines if line)


@router.get("/thumbnails/{session_id}/{name}")
def thumbnail_file(session_id: str, name: str) -> FileResponse:
    return FileResponse(_thumbnail(session_id, name))


def _thumbnail(session_id: str, name: str) -> Path:
    if not is_id(session_id) or not re.fullmatch(r"[0-9a-f]{32}\.jpg", name):
        raise HTTPException(404, "No such thumbnail")
    return inside(_root(), session_id, name)


# --- Publishing -------------------------------------------------------------------------------------------------------


@router.post("/api/thumbnail/publish", status_code=202)
def publish_video(
    background_tasks: BackgroundTasks,
    session_id: Annotated[str, Form()],
    title: Annotated[Title, Form()],
    user_id: Annotated[str, Form(min_length=1)],
    description: Annotated[str, Form(max_length=DESCRIPTION_LIMIT)] = "",
    thumbnail_url: Annotated[str, Form(max_length=200)] = "",
    x_upload_post_key: Annotated[str, Header()] = "",
) -> dict:
    """Send the session's video to YouTube in the background. Poll the status with `publish_id`."""
    session = _session(session_id)
    if not session.video or not session.video.is_file():
        raise MediaError("This session has no video to publish")
    if not x_upload_post_key.strip():
        raise MediaError("The Upload-Post key is missing. Add it in Settings.")
    thumbnail = None
    if thumbnail_url:
        prefix = f"/thumbnails/{session.id}/"
        if not thumbnail_url.startswith(prefix):
            raise HTTPException(404, "No such thumbnail")
        thumbnail = _thumbnail(session.id, thumbnail_url.removeprefix(prefix))

    publish_id, state = new_id(), {"status": "uploading", "result": None, "error": None}
    with _lock:
        _uploads[publish_id] = state
        finished = [name for name, upload in _uploads.items() if upload["status"] != "uploading"]
        for name in finished[: max(0, len(_uploads) - MAX_UPLOADS)]:
            del _uploads[name]

    def work() -> None:
        try:
            result = publish.send(
                session.video, key=x_upload_post_key, user=user_id, platforms=["youtube"], title=title,
                description=description, scheduled=None, timezone="UTC", thumbnail=thumbnail,
            )  # fmt: skip
            state.update(result=result, status="done")
        except MediaError as error:
            state.update(error=str(error), status="failed")
        except Exception:
            log.exception("Publishing %s failed", publish_id)
            state.update(error="Something went wrong. The server log has the details.", status="failed")

    background_tasks.add_task(work)
    return {"publish_id": publish_id, "status": "uploading"}


@router.get("/api/thumbnail/publish/status/{publish_id}")
def publish_status(publish_id: str) -> dict:
    with _lock:
        if state := _uploads.get(publish_id):
            return dict(state)
    raise HTTPException(404, "No such upload")
