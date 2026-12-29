"""One pass from the source file to a finished clip.

Cuts, camera, captions, hook and sound are all applied to decoded frames and encoded once, so changing a caption never
costs a generation of quality.
"""

import contextlib
import json
import tempfile
import wave
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np

from . import captions, media, reframe
from .reframe import OUT_H, OUT_W, Scene
from .transcript import Transcript, Word

Dub = Callable[[list[Word], float], tuple[np.ndarray, list[Word]]]

LEAD, TAIL = 0.12, 0.35  # room around the first and last word
LONG_PAUSE = 0.7
CAPTION_Y, CAPTION_Y_SPLIT = 0.70, 0.50  # the seam between two people covers nobody
HOOK_Y = 0.14  # where it goes when no face is in the way
HOOK_SECONDS = 3.5


@dataclass(slots=True)
class Edit:
    """Everything that decides what a clip looks like. Times are in the source."""

    start: float
    end: float
    layout: str = "auto"
    style: str = "marker"
    hook: str = ""
    keep_pauses: bool = False
    cuts: list[tuple[float, float]] = field(default_factory=list)


def ranges(edit: Edit, words: list[Word], duration: float) -> list[tuple[float, float]]:
    """The parts of the source that stay, in order: the span, minus long pauses, minus what the user cut."""
    inside = [w for w in words if edit.start - 0.01 <= (w.start + w.end) / 2 <= edit.end + 0.01]
    before = max((w.end for w in words if w.end <= edit.start + 0.01), default=0.0)
    after = min((w.start for w in words if w.start >= edit.end - 0.01), default=duration)
    begin = max(0.0, edit.start - min(LEAD, max(0.0, (edit.start - before) / 2)))
    finish = min(duration, edit.end + min(TAIL, max(0.0, (after - edit.end) * 0.8)))
    removed = [tuple(cut) for cut in edit.cuts]
    if not edit.keep_pauses:
        removed += [(a.end + 0.22, b.start - 0.12) for a, b in pairwise(inside) if b.start - a.end > LONG_PAUSE]
    kept, position = [], begin
    for a, b in sorted(removed):
        a, b = max(a, begin), min(b, finish)
        if b <= a or b <= position:
            continue
        if a - position > 0.1:
            kept.append((position, a))
        position = b
    if finish - position > 0.1:
        kept.append((position, finish))
    return kept


def output_fps(info: media.MediaInfo) -> float:
    fps = info.fps
    while fps > 31:
        fps /= 2
    return max(fps, 12.0)


@dataclass(slots=True)
class _Timeline:
    """Frame numbers in the decoded span for every output frame, and the same mapping for words."""

    begin: float
    fps: float
    picks: np.ndarray  # decoded frame index of every output frame
    pieces: list[tuple[int, int, int]]  # first decoded frame, last (exclusive), first output frame

    @classmethod
    def build(cls, kept: list[tuple[float, float]], fps: float) -> "_Timeline":
        begin, pieces, count = kept[0][0], [], 0
        for a, b in kept:
            first, last = round((a - begin) * fps), round((b - begin) * fps)
            if last > first:
                pieces.append((first, last, count))
                count += last - first
        return cls(begin, fps, np.concatenate([np.arange(a, b) for a, b, _ in pieces]), pieces)

    @property
    def duration(self) -> float:
        return len(self.picks) / self.fps

    def words(self, words: list[Word]) -> list[Word]:
        """Words that survived the cuts, on the output clock."""
        result = []
        for word in words:
            middle = ((word.start + word.end) / 2 - self.begin) * self.fps
            for first, last, out in self.pieces:
                if first <= middle < last:
                    shift = out - first
                    start = (max(first, (word.start - self.begin) * self.fps) + shift) / self.fps
                    end = (min(last, (word.end - self.begin) * self.fps) + shift) / self.fps
                    result.append(Word(word.text, start, end))
                    break
        return result

    def splice(self, sound: np.ndarray, rate: int) -> np.ndarray:
        """Cut the sound at the same frames as the picture, with short fades so that joins do not click."""
        fade = np.linspace(0, 1, round(0.008 * rate), dtype=np.float32)[:, None]
        parts = []
        for first, last, _ in self.pieces:
            part = sound[round(first / self.fps * rate) : round(last / self.fps * rate)].copy()
            if len(part) > 2 * len(fade):
                part[: len(fade)] *= fade
                part[-len(fade) :] *= fade[::-1]
            parts.append(part)
        return np.concatenate(parts)


def render(
    source: Path, info: media.MediaInfo, transcript: Transcript, edit: Edit, analysis: reframe.Analysis, out: Path,
    *, preview: Path | None = None, poster: Path | None = None, dub: Dub | None = None, language: str = "",
    progress: Callable[[float], None] = lambda _: None,
) -> float:  # fmt: skip
    """Write the clip and return its length. `preview` is a small copy without text, for the editor.

    `dub` gets the words and the length of the finished clip, and returns the sound and the words that replace them.
    """
    kept = ranges(edit, transcript.words, info.duration)
    if not kept:
        raise media.MediaError("Nothing is left of this clip: every second of it was cut")
    timeline = _Timeline.build(kept, output_fps(info))
    span = kept[-1][1] - kept[0][0]
    scenes = reframe.plan(analysis, info, edit.layout)
    language = language or transcript.language

    words, speech = timeline.words(transcript.words), None
    if dub:
        speech, words = dub(words, timeline.duration)
    if words:  # a clip may start in the middle of a sentence, but its first caption should not look like it
        first = words[0].text
        words[0] = Word(
            first[: len(first) - len(first.lstrip())] + first.lstrip()[:1].upper() + first.lstrip()[1:],
            words[0].start,
            words[0].end,
        )
    hook_y = _hook_place(edit.hook, language, timeline, scenes, analysis, info) if edit.hook.strip() else HOOK_Y
    out.with_suffix(".srt").write_text(captions.srt(words), encoding="utf-8")
    if preview:  # what the editor needs to draw the captions itself, live
        scene_starts = [[round(start, 3), kind] for start, kind in _scene_changes(timeline, scenes, analysis.start)]
        preview.with_name(f"{out.stem}.words.json").write_text(
            json.dumps(
                {
                    "language": language,
                    "hook": {"text": edit.hook, "lines": captions.hook_lines(edit.hook, language), "y": hook_y},
                    "words": [[w.text, round(w.start, 3), round(w.end, 3)] for w in words],
                    "scenes": scene_starts,
                },
                ensure_ascii=False,
            )
        )
    captioner = (
        captions.Captioner(words, captions.STYLES[edit.style], language) if edit.style in captions.STYLES else None
    )
    painter = _Painter(timeline, scenes, analysis, captioner, edit.hook, language, hook_y)

    # Decode no larger than useful: past 1440 lines a crop is already denser than the output.
    shrink = min(1.0, 1440 / min(info.width, info.height))
    width, height = media.even(info.width * shrink), media.even(info.height * shrink)

    with tempfile.TemporaryDirectory(prefix="openshorts_") as scratch:
        sound, gain = None, "anull"
        if speech is not None or info.has_audio:
            samples = speech
            if samples is None:
                samples = timeline.splice(media.audio(source, timeline.begin, span), media.SAMPLE_RATE)
            sound, gain = Path(scratch) / "sound.wav", media.loudness_filter(samples)
            _write_wav(sound, samples)

        main = media.Encoder(out, OUT_W, OUT_H, timeline.fps, sound, gain)
        small = (
            media.Encoder(preview, OUT_W, OUT_H, timeline.fps, sound, gain, crf=24, preset="veryfast", scale=(540, 960))
            if preview
            else None
        )
        total, written = len(timeline.picks), 0
        workers = 4
        with ThreadPoolExecutor(workers) as pool, main, small or contextlib.nullcontext():
            pending: deque = deque()

            def flush() -> None:
                nonlocal written
                clean, final = pending.popleft().result()
                main.write(final)
                if small:
                    small.write(clean)
                if poster and written == min(total - 1, round(timeline.fps)):
                    cv2.imwrite(
                        str(poster),
                        cv2.resize(final, (540, 960), interpolation=cv2.INTER_AREA),
                        [cv2.IMWRITE_JPEG_QUALITY, 88],
                    )
                written += 1
                if written % 15 == 0:
                    progress(written / total)

            wanted = 0
            frame = None
            decoded = media.frames(source, info, timeline.begin, span + 0.2, timeline.fps, width, height)
            shot = 0
            for index, (frame, shot) in enumerate(_with_shots(decoded, painter.shot_starts())):
                if wanted >= total:
                    break
                if index != timeline.picks[wanted]:
                    continue
                pending.append(pool.submit(painter.paint, frame, wanted, shot, small is not None))
                wanted += 1
                if len(pending) > workers * 2:
                    flush()
            # A file can end a few frames before its container says. Hold the last picture to keep the sound whole.
            while wanted < total:
                pending.append(pool.submit(painter.paint, frame, wanted, shot, small is not None))
                wanted += 1
            while pending:
                flush()
    progress(1.0)
    return timeline.duration


def _with_shots(frames: Iterable[np.ndarray], starts: list[float]) -> Iterator[tuple[np.ndarray, int]]:
    """Pair every frame with the number of the shot it belongs to.

    Shots were found at 25 frames per second, so `starts` can be a frame or two off, and one frame drawn with the
    framing of the shot before shows as a flash. Around each expected cut, the biggest change of picture decides.
    """
    shot, queue, changes = 0, [], []
    previous = None
    for index, frame in enumerate(frames):
        while not queue and shot + 1 < len(starts) and starts[shot + 1] < index - 2:  # began before this clip does
            shot += 1
        expected = starts[shot + 1] if shot + 1 < len(starts) else np.inf
        if index < expected - 3:
            yield frame, shot
            continue
        small = cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA).astype(np.int16)
        changes.append(0.0 if previous is None else float(np.abs(small - previous).mean()))
        queue.append(frame)
        previous = small
        if index >= expected + 2:
            yield from _split_at_cut(queue, changes, shot)
            shot, queue, changes, previous = shot + 1, [], [], None
    if queue:
        yield from _split_at_cut(queue, changes, shot)


def _split_at_cut(queue: list[np.ndarray], changes: list[float], shot: int) -> Iterator[tuple[np.ndarray, int]]:
    cut = int(np.argmax(changes)) if max(changes) > 6 else 0
    for i, frame in enumerate(queue):
        yield frame, shot + (i >= cut)


def _hook_place(
    hook: str, language: str, timeline: _Timeline, scenes: list[Scene], analysis: reframe.Analysis, info: media.MediaInfo
) -> float:  # fmt: skip
    """The height, as a share of the picture, at which the opening line covers the least of anybody's face."""
    width, height = captions.hook_size(hook, language)
    heads, caption_y = [], CAPTION_Y
    for index in range(0, min(len(timeline.picks), round(HOOK_SECONDS * timeline.fps)), 6):
        at = int((timeline.picks[index] / timeline.fps + timeline.begin - analysis.start) * reframe.FPS)
        scene = next((s for s in reversed(scenes) if s.first <= at), scenes[0])
        if scene.kind == "split":
            caption_y = CAPTION_Y_SPLIT
        heads += reframe.heads(analysis, scene, at, info)
    middle = OUT_W / 2
    heads = [
        (top, bottom) for left, top, right, bottom in heads if left < middle + width / 2 and right > middle - width / 2
    ]
    if not heads:
        return HOOK_Y

    def cost(y: float) -> float:
        low, high = y * OUT_H - height / 2, y * OUT_H + height / 2
        covered = sum(max(0.0, min(high, bottom) - max(low, top)) for top, bottom in heads) / len(heads)
        return covered / height + 0.25 * abs(y - HOOK_Y)

    room = [y / 100 for y in range(8, 64) if abs(y / 100 - caption_y) * OUT_H > height / 2 + 130]
    return min(room, key=cost, default=HOOK_Y)


def _scene_changes(timeline: _Timeline, scenes: list[Scene], analysis_start: float) -> list[tuple[float, str]]:
    """When the layout changes, on the clock of the finished clip."""
    changes = []
    for index, frame in enumerate(timeline.picks):
        at = int((frame / timeline.fps + timeline.begin - analysis_start) * reframe.FPS + 1e-6)
        kind = next((s.kind for s in reversed(scenes) if s.first <= at), scenes[0].kind)
        if not changes or changes[-1][1] != kind:
            changes.append((index / timeline.fps, kind))
    return changes


def _write_wav(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(samples.shape[1])
        file.setsampwidth(2)
        file.setframerate(media.SAMPLE_RATE)
        file.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


class _Painter:
    """Turns a source frame and its position in the clip into an output frame. Holds no mutable state."""

    def __init__(
        self, timeline: _Timeline, scenes: list[Scene], analysis: reframe.Analysis,
        captioner: captions.Captioner | None, hook: str, language: str, hook_y: float,
    ):  # fmt: skip
        self.timeline, self.scenes, self.captioner = timeline, scenes, captioner
        self.offset = timeline.begin - analysis.start
        self.shots, self.hook_y = analysis.shots, hook_y
        self.hook = captions.hook_sprite(hook, language) if hook.strip() else None
        self.starts = np.array([s.first for s in scenes])
        self.zoom = self._zooms()

    def shot_starts(self) -> list[float]:
        """The decoded frame at which each shot should begin."""
        return [(shot.first / reframe.FPS - self.offset) * self.timeline.fps for shot in self.shots]

    def _position(self, frame: int, shot: int | None = None) -> tuple[Scene, int]:
        """Scene and frame inside it for a decoded frame number."""
        at = int((frame / self.timeline.fps + self.offset) * reframe.FPS + 1e-6)
        if shot is not None:
            at = min(max(at, self.shots[shot].first), self.shots[shot].last - 1)
        scene = self.scenes[max(0, int(np.searchsorted(self.starts, at, side="right")) - 1)]
        return scene, min(max(at - scene.first, 0), len(scene.panes[0].source) - 1)

    def _zooms(self) -> list[float]:
        """A jump cut inside one framing looks like a glitch. Changing the size a little makes it a cut."""
        zooms, zoom = [], 1.0
        for i, (first, _, _) in enumerate(self.timeline.pieces):
            if i and self._position(self.timeline.pieces[i - 1][1] - 1)[0] is self._position(first)[0]:
                zoom = 1.1 if zoom == 1.0 else 1.0
            else:
                zoom = 1.0
            zooms.append(zoom)
        return zooms

    def paint(self, frame: np.ndarray, index: int, shot: int, want_clean: bool) -> tuple[np.ndarray | None, np.ndarray]:
        source_index = int(self.timeline.picks[index])
        scene, at = self._position(source_index, shot)
        piece = next(i for i, (a, b, _) in enumerate(self.timeline.pieces) if a <= source_index < b)
        if scene.kind == "fit":
            picture = _fit(frame, scene.panes[0].source[at])
        else:
            picture = np.empty((OUT_H, OUT_W, 3), np.uint8)
            for pane in scene.panes:
                x, y, w, h = pane.target
                zoom = self.zoom[piece] if scene.kind == "speaker" else 1.0
                picture[y : y + h, x : x + w] = _crop(frame, pane.source[at], w, h, zoom)
            if scene.kind == "split":
                picture[OUT_H // 2 - 2 : OUT_H // 2 + 2] = 12
        clean = picture.copy() if want_clean else None
        time = index / self.timeline.fps
        split = scene.kind == "split"
        if self.captioner:
            self.captioner.draw(picture, time, OUT_H * (CAPTION_Y_SPLIT if split else CAPTION_Y))
        if self.hook and time < HOOK_SECONDS:
            shown = min(1.0, time / 0.18 + 0.4, (HOOK_SECONDS - time) / 0.2)
            captions.blend(picture, self.hook, OUT_H * self.hook_y, shown)
        return clean, picture


def _crop(frame: np.ndarray, rect: np.ndarray, width: int, height: int, zoom: float = 1.0) -> np.ndarray:
    """Cut a rectangle with sub-pixel precision, so slow pans glide instead of stepping."""
    h, w = frame.shape[:2]
    left, top, rw, rh = rect[0] * w, rect[1] * h, rect[2] * w, rect[3] * h
    left, top = left + rw * (1 - 1 / zoom) / 2, top + rh * (1 - 1 / zoom) * 0.36
    sx, sy = width / rw * zoom, height / rh * zoom
    matrix = np.array([[sx, 0, -left * sx + (sx - 1) / 2], [0, sy, -top * sy + (sy - 1) / 2]])
    method = cv2.INTER_CUBIC if sx >= 0.9 else cv2.INTER_LINEAR
    return cv2.warpAffine(frame, matrix, (width, height), flags=method, borderMode=cv2.BORDER_REPLICATE)


def _fit(frame: np.ndarray, rect: np.ndarray) -> np.ndarray:
    """The whole picture over a blurred, darkened copy of itself."""
    h, w = frame.shape[:2]
    x0, y0 = round(rect[0] * w), round(rect[1] * h)
    picture = frame[y0 : y0 + round(rect[3] * h), x0 : x0 + round(rect[2] * w)]
    ph, pw = picture.shape[:2]
    scale = min(OUT_W / pw, OUT_H / ph)
    size = (min(OUT_W, round(pw * scale)), min(OUT_H, round(ph * scale)))
    front = cv2.resize(picture, size, interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
    if size == (OUT_W, OUT_H):
        return front
    crop = min(pw, round(ph * OUT_W / OUT_H))
    middle = picture[:, (pw - crop) // 2 : (pw - crop) // 2 + crop]
    tiny = cv2.GaussianBlur(cv2.resize(middle, (108, 192), interpolation=cv2.INTER_AREA), (0, 0), 7)
    result = cv2.convertScaleAbs(cv2.resize(tiny, (OUT_W, OUT_H), interpolation=cv2.INTER_CUBIC), alpha=0.6)
    top, left = (OUT_H - size[1]) // 2, (OUT_W - size[0]) // 2
    result[top : top + size[1], left : left + size[0]] = front
    return result
