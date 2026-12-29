"""The steps from a video file to clips, shared by the command line and the server."""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import dub, media, reframe, render
from .transcript import Transcript


@dataclass(frozen=True)
class Options:
    """What the user can choose before a video is processed."""

    count: int = 0  # 0 picks a number from the length of the video
    min_length: float = 15
    max_length: float = 60
    topic: str = ""
    language: str = ""  # spoken language, empty to detect
    layout: str = "auto"
    style: str = "marker"
    hooks: bool = True
    keep_pauses: bool = False
    use_llm: bool = True


def make_clip(
    source: Path, info: media.MediaInfo, transcript: Transcript, edit: render.Edit, folder: Path, name: str,
    *, preview: bool = False, dubber: dub.Dubber | None = None, cache: Path | None = None,
    progress: Callable[[float], None] = lambda _: None,
) -> float:  # fmt: skip
    """Write `name`.mp4, .srt and .jpg into `folder` and return the length of the clip."""
    kept = render.ranges(edit, transcript.words, info.duration)
    if not kept:
        raise media.MediaError("Nothing is left of this clip: every second of it was cut")
    drawn = replace(edit, hook=dubber.hook(edit.hook)) if dubber and edit.hook else edit
    begin, length = kept[0][0], kept[-1][1] - kept[0][0]
    analysis = _analysis(source, info, begin, length, cache, lambda f: progress(0.4 * f))
    return render.render(
        source, info, transcript, drawn, analysis, folder / f"{name}.mp4",
        preview=folder / f"{name}.preview.mp4" if preview else None,
        poster=folder / f"{name}.jpg",
        dub=dubber, language=dubber.language if dubber else "",
        progress=lambda f: progress(0.4 + 0.6 * f),
    )  # fmt: skip


def _analysis(
    source: Path, info: media.MediaInfo, begin: float, length: float, cache: Path | None,
    progress: Callable[[float], None],
) -> reframe.Analysis:  # fmt: skip
    """Finding faces is the slow half. Reuse it while the clip still lies inside the analysed span."""
    if cache and cache.exists():
        saved = reframe.Analysis.from_dict(json.loads(cache.read_text()))
        if saved.start <= begin + 0.02 and begin + length <= saved.start + saved.frames / reframe.FPS + 0.08:
            progress(1.0)
            return saved
    result = reframe.analyse(source, info, begin, length, progress)
    if cache:
        cache.write_text(json.dumps(result.to_dict()))
    return result


def edit_for(start: float, end: float, hook: str, options: Options) -> render.Edit:
    return render.Edit(
        start, end, layout=options.layout, style=options.style, hook=hook if options.hooks else "",
        keep_pauses=options.keep_pauses,
    )  # fmt: skip
