"""Projects on disk and the workers that fill them.

One folder per project: source video, transcript.json, project.json, and one folder per clip. project.json is the
truth; the copy in memory is a cache of it. Nothing is deleted unless the user asks, or sets a retention time.
"""

import contextlib
import json
import logging
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from . import captions, ingest, llm, media, moments, reframe
from .config import settings
from .dub import TARGETS, VOICES_GENDER, Dubber
from .extras import storage
from .llm import LLMUnavailable
from .pipeline import Options, make_clip
from .render import Edit, ranges
from .transcript import Transcript, Word, join, transcribe

log = logging.getLogger(__name__)

EDITABLE = {"start", "end", "layout", "style", "hook", "keep_pauses", "cuts", "dub", "title", "description", "hashtags"}
WITHOUT_RENDER = {"title", "description", "hashtags"}


class Cancelled(Exception):
    pass


class Superseded(Exception):
    """The clip was edited while it was being rendered. A newer render is already queued."""


class NotFound(LookupError):
    pass


class Studio:
    def __init__(self, root: Path | None = None, workers: int | None = None):
        self.root = root or settings.projects_dir
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._projects: dict[str, dict] = {}
        self._cancelled: set[str] = set()
        self._processing = ThreadPoolExecutor(workers or settings.jobs, thread_name_prefix="process")
        # Edits get their own worker, so changing a caption does not wait for the next long video.
        self._rendering = ThreadPoolExecutor(1, thread_name_prefix="render")
        self._load()

    # --- Reading ---

    def list(self) -> list[dict]:
        with self._lock:
            projects = sorted(self._projects.values(), key=lambda p: -p["created"])
            return [
                {key: p[key] for key in ("id", "title", "created", "state", "stage", "progress", "error", "duration")}
                | {
                    "clips": len(p["clips"]),
                    "posters": [url for c in p["clips"][:4] if (url := self._urls(p["id"], c).get("poster"))],
                }
                for p in projects
            ]

    def get(self, project_id: str) -> dict:
        with self._lock:
            project = self._project(project_id)
            copy = json.loads(json.dumps(project))
        for clip in copy["clips"]:
            clip["urls"] = self._urls(project_id, clip)
        copy["source_url"] = f"/media/{project_id}/{copy['source']}" if copy.get("source") else None
        return copy

    def transcript(self, project_id: str) -> Transcript:
        self._project(project_id)
        path = self.root / project_id / "transcript.json"
        if not path.exists():
            raise NotFound("The transcript is not ready yet")
        return Transcript.from_dict(json.loads(path.read_text()))

    def file(self, project_id: str, name: str) -> Path:
        """A media file of the project, or NotFound. The name comes from a URL, so it is checked against the folder."""
        self._project(project_id)
        folder = (self.root / project_id).resolve()
        path = (folder / name).resolve()
        if not path.is_relative_to(folder) or path.suffix.lower() not in MEDIA_SUFFIXES or not path.is_file():
            raise NotFound("No such file")
        return path

    def clip_file(self, project_id: str, clip_id: str) -> tuple[Path, dict]:
        """The finished video of a clip and its description."""
        with self._lock:
            clip = self._clip(self._project(project_id), clip_id)
            if not clip["revision"]:
                raise NotFound("This clip has not been rendered yet")
            return self.root / project_id / "clips" / clip_id / f"{clip['revision']}.mp4", dict(clip)

    def captions(self, project_id: str, clip_id: str) -> dict:
        """The words of a finished clip grouped the way every caption style groups them."""
        video, _ = self.clip_file(project_id, clip_id)
        data = json.loads(video.with_name(f"{video.stem}.words.json").read_text())
        words = [Word(*word) for word in data["words"]]
        return {
            "language": data["language"],
            "hook": data["hook"],
            "scenes": data["scenes"],
            "pages": {
                name: [
                    [
                        round(page.start, 3),
                        round(page.end, 3),
                        [[text, w.start] for text, w in zip(texts, page.words, strict=True)],
                        size,
                        lines,
                    ]
                    for page in captions.pages(words, style)
                    for texts in [[captions.display(w.text, style) for w in page.words]]
                    for size, _, _, lines in [captions.arrange(texts, style, data["language"])]
                ]
                for name, style in captions.STYLES.items()
            },
        }

    # --- Creating ---

    def create(self, options: Options, *, url: str = "", title: str = "") -> str:
        """Register a project. Call `start` when its source file, if any, is in `folder(id)`."""
        project_id = uuid.uuid4().hex[:12]
        (self.root / project_id).mkdir()
        project = {
            "id": project_id, "title": title or url, "created": time.time(), "url": url, "source": None,
            "state": "queued", "stage": "Waiting", "progress": 0.0, "error": None, "notes": [],
            "duration": 0.0, "width": 0, "height": 0, "language": "", "options": asdict(options), "clips": [],
        }  # fmt: skip
        with self._lock:
            self._projects[project_id] = project
            self._save(project_id)
        return project_id

    def folder(self, project_id: str) -> Path:
        self._project(project_id)
        return self.root / project_id

    def start(self, project_id: str, source: Path | None = None) -> None:
        if source:
            self._update(project_id, source=source.name)
        self._cancelled.discard(project_id)
        self._processing.submit(self._guard, project_id, self._process)

    def retry(self, project_id: str) -> None:
        with self._lock:
            project = self._project(project_id)
            if project["state"] not in ("failed", "cancelled"):
                raise ValueError("This project is not stopped")
            project.update(state="queued", stage="Waiting", progress=0.0, error=None, notes=[])
            for clip in project["clips"]:
                if not clip["revision"]:
                    clip.update(state="queued", error=None)
            self._save(project_id)
        self.start(project_id)

    def cancel(self, project_id: str) -> None:
        with self._lock:
            project = self._project(project_id)
            if project["state"] in ("queued", "working"):
                self._cancelled.add(project_id)
                project.update(state="cancelled", stage="Stopped")
                for clip in project["clips"]:
                    if not clip["revision"] and clip["state"] in ("queued", "rendering"):
                        clip.update(state="failed", error="Stopped")
                self._save(project_id)

    def delete(self, project_id: str) -> None:
        with self._lock:
            self._project(project_id)
            self._cancelled.add(project_id)
            del self._projects[project_id]
        shutil.rmtree(self.root / project_id, ignore_errors=True)

    # --- Clips ---

    def add_clip(self, project_id: str, start: float, end: float) -> str:
        transcript = self.transcript(project_id)
        with self._lock:
            project = self._project(project_id)
            text = join(transcript.between(start, end))
            clip = self._new_clip(
                project,
                moments.Moment(start, end, 0, "", title=moments.shorten(text, 60) or "Untitled", picked_by="you"),
            )
            self._check(project, clip)
            clip["unwritten"] = project["options"]["use_llm"]
            project["clips"].append(clip)
            self._save(project_id)
        self.render_clip(project_id, clip["id"])
        return clip["id"]

    def edit_clip(self, project_id: str, clip_id: str, changes: dict) -> None:
        unknown = changes.keys() - EDITABLE
        if unknown:
            raise ValueError(f"Cannot change {', '.join(sorted(unknown))}")
        with self._lock:
            project = self._project(project_id)
            clip = self._clip(project, clip_id)
            changed = {key: value for key, value in changes.items() if clip[key] != value}
            self._check(project, clip | changed)
            clip.update(changed)
            self._save(project_id)
        if changed.keys() - WITHOUT_RENDER:
            self.render_clip(project_id, clip_id)

    def delete_clip(self, project_id: str, clip_id: str) -> None:
        with self._lock:
            project = self._project(project_id)
            project["clips"].remove(self._clip(project, clip_id))
            self._save(project_id)
        shutil.rmtree(self.root / project_id / "clips" / clip_id, ignore_errors=True)

    def fix_words(self, project_id: str, fixes: dict[int, str]) -> None:
        """Correct misheard words, then render again the clips that say them."""
        with self._lock:
            transcript = self.transcript(project_id)
            for index, text in fixes.items():
                if not 0 <= index < len(transcript.words) or not text.strip():
                    raise ValueError("There is no such word")
                old = transcript.words[index]
                old.text = old.text[: len(old.text) - len(old.text.lstrip())] + text.strip()
            _write_json(self.root / project_id / "transcript.json", transcript.to_dict())
        times = [transcript.words[i].start for i in fixes]
        for clip in self.get(project_id)["clips"]:
            # A clip nobody has started on reads the corrected transcript when its turn comes.
            begun = clip["revision"] or clip["state"] == "rendering"
            if begun and any(clip["start"] - 0.01 <= t <= clip["end"] for t in times):
                self.render_clip(project_id, clip["id"])

    def render_clip(self, project_id: str, clip_id: str) -> None:
        with self._lock:
            clip = self._clip(self._project(project_id), clip_id)
            clip.update(state="queued", progress=0.0, error=None, wanted=clip["wanted"] + 1)
            self._save(project_id)
            wanted = clip["wanted"]
        self._rendering.submit(self._guard_clip, project_id, clip_id, wanted)

    def _new_clip(self, project: dict, moment: moments.Moment) -> dict:
        options = project["options"]
        return {
            "id": uuid.uuid4().hex[:8], "start": round(moment.start, 3), "end": round(moment.end, 3),
            "layout": options["layout"], "style": options["style"], "hook": moment.hook if options["hooks"] else "",
            "keep_pauses": options["keep_pauses"], "cuts": [], "dub": None,
            "title": moment.title, "description": moment.description, "hashtags": moment.hashtags,
            "score": moment.score, "criteria": moment.criteria, "reason": moment.reason, "picked_by": moment.picked_by,
            "state": "queued", "progress": 0.0, "error": None, "wanted": 0, "revision": 0, "length": 0.0,
        }  # fmt: skip

    @staticmethod
    def _check(project: dict, clip: dict) -> None:
        if not 0 <= clip["start"] < clip["end"] <= project["duration"] + 0.5:
            raise ValueError("The clip must start before it ends, inside the video")
        if clip["end"] - clip["start"] < 1:
            raise ValueError("A clip must last at least one second")
        if clip["end"] - clip["start"] > 600:
            raise ValueError("A clip can last ten minutes at most")
        if clip["layout"] not in reframe.LAYOUTS:
            raise ValueError(f"Layout must be one of {', '.join(reframe.LAYOUTS)}")
        if clip["style"] not in captions.STYLE_NAMES:
            raise ValueError(f"Caption style must be one of {', '.join(captions.STYLE_NAMES)}")
        if any(len(cut) != 2 or cut[0] >= cut[1] for cut in clip["cuts"]):
            raise ValueError("Every cut needs a start before its end")
        if clip["dub"] and (
            clip["dub"].get("language") not in TARGETS or clip["dub"].get("voice") not in VOICES_GENDER
        ):
            raise ValueError("That dubbing language or voice is not available")

    # --- Work ---

    def _process(self, project_id: str) -> None:
        folder = self.root / project_id
        project = self.get(project_id)
        options = Options(**project["options"])
        stage = lambda name, a, b: self._stage(project_id, name, a, b)  # noqa: E731
        notify = lambda text: self._note(project_id, text)  # noqa: E731

        if not project["source"]:
            source, title = ingest.download(project["url"], folder, stage("Downloading", 0.0, 0.1))
            self._update(project_id, source=source.name, title=title)
        else:
            source = folder / project["source"]
        info = media.probe(source)
        self._update(project_id, duration=info.duration, width=info.width, height=info.height)

        saved = folder / "transcript.json"
        if saved.exists():
            transcript = Transcript.from_dict(json.loads(saved.read_text()))
        elif info.has_audio:
            transcript = transcribe(
                source, info.duration, options.language or None, stage("Transcribing", 0.1, 0.4), notify
            )
            _write_json(saved, transcript.to_dict())
        else:
            transcript = Transcript("en", [])
        self._update(project_id, language=transcript.language)
        if not transcript.words:
            raise media.MediaError("No speech was found in this video. OpenShorts picks clips from what is said.")

        if not project["clips"]:
            found = moments.find(
                transcript, info.duration, count=options.count, min_length=options.min_length,
                max_length=options.max_length, topic=options.topic, use_llm=options.use_llm,
                progress=stage("Choosing moments", 0.4, 0.55), notify=notify,
            )  # fmt: skip
            if not found:
                raise media.MediaError("No passage fits those settings. Allow shorter clips or a wider topic.")
            self._update(project_id, clips=[self._new_clip(project, m) for m in found])

        clips = self.get(project_id)["clips"]
        for i, clip in enumerate(clips):
            if clip["revision"]:
                continue
            a, b = (0.55 + 0.45 * (i + k) / len(clips) for k in (0, 1))
            report = stage(f"Making clip {i + 1} of {len(clips)}", a, b)
            with contextlib.suppress(NotFound, Superseded):  # deleted or edited while the rest are being made
                self._render(project_id, clip["id"], clip["wanted"], source, info, report)

    def _render(
        self, project_id: str, clip_id: str, wanted: int, source: Path, info: media.MediaInfo,
        report: Callable[[float], None] = lambda _: None,
    ) -> None:  # fmt: skip
        with self._lock:
            clip = self._clip(self._project(project_id), clip_id)
            if clip["wanted"] != wanted:  # edited again since: only the newest version is worth making
                return
            clip.update(state="rendering", progress=0.0)
            transcript = self.transcript(project_id)  # read now, because words may have been corrected since
            revision = clip["revision"] + 1
            edit = Edit(
                clip["start"], clip["end"], clip["layout"], clip["style"], clip["hook"], clip["keep_pauses"],
                [tuple(cut) for cut in clip["cuts"]],
            )  # fmt: skip
            dubbing = clip["dub"]

        def on_progress(fraction: float) -> None:
            report(fraction)
            with self._lock:
                current = self._clip(self._project(project_id), clip_id)
                if current["wanted"] != wanted:
                    raise Superseded
                current["progress"] = round(fraction, 3)

        folder = self.root / project_id / "clips" / clip_id
        folder.mkdir(parents=True, exist_ok=True)
        try:
            length = make_clip(
                source, info, transcript, edit, folder, str(revision), preview=True,
                dubber=Dubber(**dubbing) if dubbing else None, cache=folder / "analysis.json", progress=on_progress,
            )  # fmt: skip
        except (media.MediaError, LLMUnavailable) as error:
            with self._lock:
                self._clip(self._project(project_id), clip_id).update(state="failed", error=str(error))
                self._save(project_id)
            return
        with self._lock:
            self._clip(self._project(project_id), clip_id).update(
                state="ready", progress=1.0, revision=revision, length=round(length, 2),
                kept=[[round(a, 3), round(b, 3)] for a, b in ranges(edit, transcript.words, info.duration)],
            )  # fmt: skip
            self._save(project_id)
        for old in folder.glob(f"{revision - 1}.*"):
            old.unlink(missing_ok=True)
        try:
            storage.backup([folder / f"{revision}.mp4", folder / f"{revision}.srt"], f"{project_id}/{clip_id}")
        except media.MediaError as error:  # the clip is safe on this disk, so this is a remark and not a failure
            self._note(project_id, str(error))

    def _guard(self, project_id: str, work: Callable[[str], None]) -> None:
        try:
            if project_id in self._cancelled:
                return
            self._update(project_id, state="working")
            work(project_id)
            self._update(project_id, state="ready", stage="Ready", progress=1.0)
        except (Cancelled, NotFound):
            pass
        except (media.MediaError, LLMUnavailable) as error:
            self._fail(project_id, str(error))
        except Exception:
            log.exception("Project %s failed", project_id)
            self._fail(project_id, "Something went wrong. The server log has the details.")

    def _guard_clip(self, project_id: str, clip_id: str, wanted: int) -> None:
        try:
            self._write_copy(project_id, clip_id)
            project = self.get(project_id)
            source = self.root / project_id / project["source"]
            self._render(project_id, clip_id, wanted, source, media.probe(source))
        except (Superseded, NotFound):
            pass
        except Exception:
            log.exception("Clip %s of project %s failed", clip_id, project_id)
            with self._lock, contextlib.suppress(NotFound):
                self._clip(self._project(project_id), clip_id).update(
                    state="failed", error="Something went wrong. The server log has the details."
                )
                self._save(project_id)

    def _write_copy(self, project_id: str, clip_id: str) -> None:
        """Title, opening line and post text for a clip the user added, as the chosen clips have."""
        with self._lock:
            clip = dict(self._clip(self._project(project_id), clip_id))
        if not clip.get("unwritten"):
            return
        moment = moments.Moment(clip["start"], clip["end"], 0, "")
        with contextlib.suppress(LLMUnavailable):  # it already has a title from its first words
            llm.require()
            moments.write([moment], self.transcript(project_id), True, lambda _: None)
        with self._lock:
            project = self._project(project_id)
            current = self._clip(project, clip_id)
            fresh = {"title": moment.title, "description": moment.description, "hashtags": moment.hashtags}
            if project["options"]["hooks"]:
                fresh["hook"] = moment.hook
            # Keep whatever the user typed in the meantime.
            current.update({k: v for k, v in fresh.items() if v and current[k] == clip[k]}, unwritten=False)
            self._save(project_id)

    def _stage(self, project_id: str, name: str, begin: float, end: float) -> Callable[[float], None]:
        self._update(project_id, stage=name, progress=round(begin, 3))

        def report(fraction: float) -> None:
            if project_id in self._cancelled:
                raise Cancelled
            with self._lock:
                self._project(project_id)["progress"] = round(begin + (end - begin) * fraction, 3)

        return report

    # --- Storage ---

    def _load(self) -> None:
        unfinished: list[tuple[str, str]] = []
        for path in self.root.glob("*/project.json"):
            try:
                project = json.loads(path.read_text())
            except (OSError, ValueError):
                log.warning("Skipping unreadable project %s", path.parent.name)
                continue
            if project["state"] in ("queued", "working"):
                project.update(state="failed", error="The server stopped before this was finished. Press Try again.")
            for clip in project["clips"]:
                if clip["state"] in ("queued", "rendering"):
                    # An edit that was not rendered yet is taken up again. A first render waits for "Try again".
                    clip.update(state="queued") if clip["revision"] else clip.update(
                        state="failed", error="Interrupted"
                    )
            self._projects[project["id"]] = project
            unfinished += [(project["id"], clip["id"]) for clip in project["clips"] if clip["state"] == "queued"]
        for project_id, clip_id in unfinished:
            self.render_clip(project_id, clip_id)

    def expire(self, hours: float) -> None:
        """Delete finished projects older than `hours`."""
        limit = time.time() - hours * 3600
        with self._lock:
            old = [
                p["id"]
                for p in self._projects.values()
                if p["created"] < limit and p["state"] not in ("queued", "working")
            ]
        for project_id in old:
            self.delete(project_id)

    def close(self) -> None:
        with self._lock:
            self._cancelled.update(self._projects)
        self._processing.shutdown(wait=False, cancel_futures=True)
        self._rendering.shutdown(wait=False, cancel_futures=True)

    def _project(self, project_id: str) -> dict:
        try:
            return self._projects[project_id]
        except KeyError:
            raise NotFound("No such project") from None

    @staticmethod
    def _clip(project: dict, clip_id: str) -> dict:
        for clip in project["clips"]:
            if clip["id"] == clip_id:
                return clip
        raise NotFound("No such clip")

    def _update(self, project_id: str, **fields) -> None:
        with self._lock:
            self._project(project_id).update(fields)
            self._save(project_id)

    def _note(self, project_id: str, text: str) -> None:
        with self._lock:
            notes = self._project(project_id)["notes"]
            if text not in notes:
                notes.append(text)
            self._save(project_id)

    def _fail(self, project_id: str, message: str) -> None:
        with contextlib.suppress(NotFound):
            self._update(project_id, state="failed", stage="Stopped", error=message)

    def _save(self, project_id: str) -> None:
        _write_json(self.root / project_id / "project.json", self._projects[project_id])

    @staticmethod
    def _urls(project_id: str, clip: dict) -> dict[str, str]:
        if not clip["revision"]:
            return {}
        base = f"/media/{project_id}/clips/{clip['id']}/{clip['revision']}"
        return {
            "video": f"{base}.mp4",
            "preview": f"{base}.preview.mp4",
            "poster": f"{base}.jpg",
            "subtitles": f"{base}.srt",
        }


MEDIA_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".jpg", ".srt"}


def _write_json(path: Path, data: object) -> None:
    partial = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")  # two threads may write at once
    partial.write_text(json.dumps(data, ensure_ascii=False))
    partial.replace(path)
