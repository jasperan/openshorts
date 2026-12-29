"""From a wide picture to a tall one: find shots and faces, decide the layout, plan the camera.

Everything here is decided before a single output frame is drawn, so the camera can look ahead: it holds still while
the subject stays near the middle and moves smoothly when it must, instead of chasing the last detection.

Coordinates are fractions of the source picture. Time is counted in analysis frames, 25 per second.
"""

from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np

from . import media, speaker
from .config import MODELS_DIR

FPS = speaker.FPS
DETECT_EVERY = 3
DETECT_WIDTH = 960  # plenty for a face in a wide shot, and five times faster than 1080p
FACE_WIDTH = 1280  # the speaker network needs to see lips
GLANCE_EVERY = 5
LAYOUTS = ("auto", "speaker", "split", "fit")
OUT_W, OUT_H = 1080, 1920


@dataclass(slots=True)
class Track:
    """One face inside one shot. `boxes` holds centre x, centre y, width, height for every frame of the shot."""

    boxes: np.ndarray
    seen: float  # share of the shot in which the face was detected
    talking: np.ndarray | None = None  # speaking score per frame, above zero means talking
    window: tuple[float, float, float, float] | None = None  # the video-call tile this face sits in, if any


@dataclass(slots=True)
class Shot:
    first: int
    last: int  # exclusive
    tracks: list[Track]
    floor: float = 1.0  # the top of a name bar at the bottom of the picture, if one appears


@dataclass(slots=True)
class Analysis:
    start: float
    frames: int
    area: tuple[float, float, float, float]  # left, top, right, bottom without black bars
    shots: list[Shot]

    def to_dict(self) -> dict:
        return {
            "start": self.start, "frames": self.frames, "area": self.area,
            "shots": [
                {
                    "first": s.first, "last": s.last, "floor": s.floor,
                    "tracks": [
                        {
                            "boxes": np.round(t.boxes, 4).tolist(), "seen": round(t.seen, 3), "window": t.window,
                            "talking": None if t.talking is None else np.round(t.talking, 2).tolist(),
                        }
                        for t in s.tracks
                    ],
                }
                for s in self.shots
            ],
        }  # fmt: skip

    @classmethod
    def from_dict(cls, data: dict) -> "Analysis":
        shots = [
            Shot(
                s["first"], s["last"],
                [
                    Track(
                        np.array(t["boxes"], np.float64), t["seen"],
                        None if t["talking"] is None else np.array(t["talking"], np.float64),
                        tuple(t["window"]) if t["window"] else None,
                    )
                    for t in s["tracks"]
                ],
                s["floor"],
            )
            for s in data["shots"]
        ]  # fmt: skip
        return cls(data["start"], data["frames"], tuple(data["area"]), shots)


# --- Analysis ---------------------------------------------------------------------------------------------------------


def analyse(
    path: Path, info: media.MediaInfo, start: float, duration: float,
    progress: Callable[[float], None] = lambda _: None,
) -> Analysis:  # fmt: skip
    width, height = _size(info, DETECT_WIDTH)
    expected = max(1, round(duration * FPS))

    changes: list[float] = []
    detections: dict[int, np.ndarray] = {}
    row_peak, column_peak = np.zeros(height), np.zeros(width)
    glances: list[np.ndarray] = []  # tiny grey pictures, five a second
    previous, count = None, 0
    workers = 4
    detectors = deque(_detector(width, height) for _ in range(workers))
    with ThreadPoolExecutor(workers) as pool:
        pending: deque = deque()

        def collect() -> None:
            index, detector, future = pending.popleft()
            detections[index] = future.result()
            detectors.append(detector)

        for index, frame in enumerate(media.frames(path, info, start, duration, FPS, width, height)):
            small = cv2.cvtColor(cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
            small = small.astype(np.int16)
            changes.append(0.0 if previous is None else float(np.abs(small - previous).mean()))
            previous = small
            if index % GLANCE_EVERY == 0:
                tiny = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
                glances.append(cv2.cvtColor(tiny, cv2.COLOR_BGR2GRAY))
            if index % FPS == 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                row_peak = np.maximum(row_peak, np.percentile(gray, 98, axis=1))
                column_peak = np.maximum(column_peak, np.percentile(gray, 98, axis=0))
            if index % DETECT_EVERY == 0:
                if not detectors:
                    collect()
                detector = detectors.popleft()
                pending.append((index, detector, pool.submit(_detect, detector, frame)))
            count = index + 1
            if index % 50 == 0:
                progress(0.7 * index / expected)
        while pending:
            collect()

    left, right = _bars(column_peak)
    top, bottom = _bars(row_peak)
    shots = [
        Shot(
            first,
            last,
            _track({i - first: d for i, d in detections.items() if first <= i < last}, last - first),
            _floor(glances[-(-first // GLANCE_EVERY) : -(-last // GLANCE_EVERY)]),
        )
        for first, last in _shots(changes)
    ]
    analysis = Analysis(start, count, (left, top, right, bottom), shots)
    _score_speakers(analysis, path, info)
    progress(1.0)
    return analysis


def _size(info: media.MediaInfo, longest: int) -> tuple[int, int]:
    scale = min(1.0, longest / max(info.width, info.height))
    return media.even(info.width * scale), media.even(info.height * scale)


def _shots(changes: list[float]) -> list[tuple[int, int]]:
    """A cut is a frame that differs from the last one far more than its neighbours do."""
    values = np.array(changes)
    cuts = [0]
    for i in range(1, len(values)):
        around = np.concatenate([values[max(1, i - 6) : i], values[i + 1 : i + 7]])
        usual = float(np.median(around)) if len(around) else 0.0
        if values[i] > 12 and values[i] > 3 * usual and i - cuts[-1] >= 8:
            cuts.append(i)
    if len(values) - cuts[-1] < 8 and len(cuts) > 1:
        cuts.pop()
    return list(zip(cuts, [*cuts[1:], len(values)], strict=True))


def _floor(glances: list[np.ndarray]) -> float:
    """Where a name bar starts, or 1. Cut down to a vertical picture, such a bar shows half a name.

    A bar is a wide block low in the picture that arrives within a second and then does not change at all. People and
    the things they move never fill a rectangle like that.
    """
    height, width = (90, 160)
    for i in range(2, len(glances) - 7):
        held = np.stack(glances[i + 3 : i + 8]).astype(np.int16)
        new = (np.abs(held[0] - glances[i - 2]) > 22) & (np.ptp(held, axis=0) < 8)
        new[: round(0.6 * height)] = False
        rows = np.flatnonzero(new.mean(axis=1) > 0.3)
        if not 0.03 * height <= len(rows) <= 0.3 * height:
            continue
        band = new[rows[0] : rows[-1] + 1]
        columns = np.flatnonzero(band.mean(axis=0) > 0.5)
        if len(columns) >= 0.25 * width and band[:, columns[0] : columns[-1] + 1].mean() > 0.75:
            return float(rows[0] / height)
    return 1.0


def _bars(peaks: np.ndarray) -> tuple[float, float]:
    """Where the picture starts and ends when a file has black bars baked in."""
    lit = np.flatnonzero(peaks > 26)
    if not len(lit):
        return 0.0, 1.0
    size = len(peaks)
    first, last = lit[0] / size, (lit[-1] + 1) / size
    # One dark edge is a dark scene. Bars come in pairs, or are thin.
    first, last = (0.0 if first < 0.008 else first + 0.003), (1.0 if last > 0.992 else last - 0.003)
    return (float(first), float(last)) if last - first > 0.5 else (0.0, 1.0)


def _detector(width: int, height: int):
    return cv2.FaceDetectorYN.create(
        str(MODELS_DIR / "face_detection_yunet_2023mar.onnx"), "", (width, height), 0.6, 0.3, 50
    )


def _detect(detector, frame: np.ndarray) -> np.ndarray:
    """(n, 5): centre x, centre y, width, height as fractions, then confidence."""
    found = detector.detect(frame)[1]
    if found is None:
        return np.empty((0, 5))
    h, w = frame.shape[:2]
    x, y, bw, bh = found[:, 0], found[:, 1], found[:, 2], found[:, 3]
    return np.stack([(x + bw / 2) / w, (y + bh / 2) / h, bw / w, bh / h, found[:, -1]], axis=1)


def _track(detections: dict[int, np.ndarray], length: int) -> list[Track]:
    """Link detections of the same face through one shot, then fill the gaps."""
    chains: list[list[tuple[int, np.ndarray]]] = []
    for index in sorted(detections):
        free = list(range(len(chains)))
        for face in sorted(detections[index], key=lambda f: -f[4]):
            best, best_distance = None, 1.0
            for c in free:
                last = chains[c][-1][1]
                # Distance in face sizes. Inside a shot people stay put, so a face that vanished can be picked up again.
                size = max(last[3], face[3], 1e-6)
                distance = float(np.hypot((face[0] - last[0]) * last[2] / max(last[2], 1e-6), face[1] - last[1]) / size)
                if distance < best_distance and 0.5 < face[3] / max(last[3], 1e-6) < 2:
                    best, best_distance = c, distance
            if best is None:
                chains.append([(index, face)])
            else:
                chains[best].append((index, face))
                free.remove(best)

    samples = max(1, len(detections))
    tracks = []
    for chain in chains:
        seen = len(chain) / samples
        if seen < 0.25 or len(chain) < 2:
            continue
        at = np.array([i for i, _ in chain])
        values = np.array([f[:4] for _, f in chain])
        boxes = np.stack([np.interp(np.arange(length), at, _median(values[:, k], 5)) for k in range(4)], axis=1)
        tracks.append(Track(boxes, seen))
    if not tracks:
        return []
    biggest = max(float(np.median(t.boxes[:, 3])) for t in tracks)
    tracks = [t for t in tracks if np.median(t.boxes[:, 3]) >= 0.4 * biggest]
    return sorted(tracks, key=lambda t: float(np.median(t.boxes[:, 0])))


def _median(values: np.ndarray, size: int) -> np.ndarray:
    if len(values) < 3:
        return values
    padded = np.pad(values, size // 2, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, size), axis=1)


def _smooth(values: np.ndarray, seconds: float) -> np.ndarray:
    """Gaussian smoothing that looks both ways, so it adds no lag."""
    sigma = seconds * FPS
    reach = max(1, int(3 * sigma))
    kernel = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    return np.convolve(np.pad(values, reach, mode="edge"), kernel / kernel.sum(), mode="valid")


def _score_speakers(analysis: Analysis, path: Path, info: media.MediaInfo) -> None:
    """Fill `talking` and `window` where a shot shows more than one person. One person needs no choice."""
    busy = [s for s in analysis.shots if len(s.tracks) > 1]
    if not busy or not info.has_audio:
        return
    width, height = _size(info, FACE_WIDTH)
    sound = media.audio(path, analysis.start, analysis.frames / FPS, speaker.AUDIO_RATE, 1)[:, 0]
    for shot in busy:
        faces: list[list[np.ndarray]] = [[] for _ in shot.tracks]
        begin = analysis.start + shot.first / FPS
        length = shot.last - shot.first
        average, samples = np.zeros((height, width), np.float32), 0
        for i, frame in enumerate(media.frames(path, info, begin, length / FPS, FPS, width, height)):
            if i >= length:
                break
            for crops, track in zip(faces, shot.tracks, strict=True):
                crops.append(_face_crop(frame, track.boxes[i]))
            if i % 10 == 0:
                average += cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                samples += 1
        offset = shot.first * speaker.AUDIO_RATE // FPS
        for crops, track in zip(faces, shot.tracks, strict=True):
            crops.extend([crops[-1]] * (length - len(crops)))
            clip = sound[offset : offset + length * speaker.AUDIO_RATE // FPS]
            track.talking = speaker.speaking(clip, np.stack(crops))
            track.window = _window(average / max(1, samples), track)


def _window(average: np.ndarray, track: Track) -> tuple[float, float, float, float] | None:
    """The edges of the tile around a face in a recorded video call.

    A tile has straight sides that never move. Averaged over a shot, such a side is a line of steps with no gap across
    the whole width of the face and more, which furniture and walls behind a person almost never are.
    """
    h, w = average.shape
    x, y, fw, fh = np.median(track.boxes, axis=0)
    columns = slice(max(0, int((x - fw) * w)), min(w, int((x + fw) * w)))
    rows = slice(max(0, int((y - fh * 0.8) * h)), min(h, int((y + fh * 0.8) * h)))

    def sides(steps: np.ndarray, before: float, after: float, size: int) -> tuple[float | None, float | None]:
        lines = np.flatnonzero((np.abs(steps) > 7).mean(axis=1) > 0.97) / size
        below, above = lines[lines < before], lines[lines > after]
        return (float(below.max()) if len(below) else None), (float(above.min()) if len(above) else None)

    vertical = average[2:, columns] - average[:-2, columns]
    horizontal = (average[rows, 2:] - average[rows, :-2]).T
    t, b = sides(vertical, y - fh * 0.55, y + fh * 0.55, h)
    le, r = sides(horizontal, x - fw * 0.6, x + fw * 0.6, w)
    if None in (t, b, le, r):
        return None
    inset = 0.006
    return le + inset, t + inset * w / h, r - inset, b - inset * w / h


def _face_crop(frame: np.ndarray, box: np.ndarray) -> np.ndarray:
    """The crop the speaker network was trained on: the middle of a padded square around the face."""
    h, w = frame.shape[:2]
    cx, cy, half = box[0] * w, box[1] * h, max(box[2] * w, box[3] * h) / 2
    # Training crops span 2.8 half-sizes with the face centre 1/2.8 from the top; the network sees their middle half.
    side = 1.4 * half
    left, top = cx - side / 2, cy - half + 0.7 * half
    scale = speaker.FACE / side
    crop = cv2.warpAffine(
        frame, np.array([[scale, 0, -left * scale], [0, scale, -top * scale]]), (speaker.FACE, speaker.FACE),
        flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(110, 110, 110),
    )  # fmt: skip
    return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)


# --- Layout -----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Pane:
    """A moving rectangle of the source shown in a fixed rectangle of the output."""

    source: np.ndarray  # (frames, 4): left, top, width, height as fractions of the source
    target: tuple[int, int, int, int]  # x, y, width, height in output pixels


@dataclass(slots=True)
class Scene:
    first: int
    last: int
    kind: str  # speaker, split or fit
    panes: list[Pane]


def plan(analysis: Analysis, info: media.MediaInfo, layout: str = "auto") -> list[Scene]:
    scenes: list[Scene] = []
    for shot in analysis.shots:
        scenes.extend(_plan_shot(analysis, shot, info, layout))
    return scenes


def _plan_shot(analysis: Analysis, shot: Shot, info: media.MediaInfo, layout: str) -> Iterator[Scene]:
    left, top, right, bottom = area = analysis.area
    aspect = (right - left) * info.width / ((bottom - top) * info.height)
    whole = Pane(np.tile([left, top, right - left, bottom - top], (shot.last - shot.first, 1)), (0, 0, OUT_W, OUT_H))
    if aspect <= OUT_W / OUT_H * 1.02:  # already vertical
        yield Scene(shot.first, shot.last, "fit", [whole])
        return
    tracks = shot.tracks
    if layout == "fit" or not tracks or (layout == "auto" and _is_inset(tracks)):
        yield Scene(shot.first, shot.last, "fit", [whole])
        return

    chins = max(float(np.median(t.boxes[:, 1] + t.boxes[:, 3] / 2)) for t in tracks)
    if chins + 0.05 < shot.floor - 0.01 < bottom:
        bottom = shot.floor - 0.01
        area = (left, top, right, bottom)

    order = _speakers(shot)
    talked = [i for i, _ in sorted(_shares(order, shot).items(), key=lambda item: -item[1])]
    apart = len(tracks) > 1 and _apart(tracks, info, area)
    if layout == "split" and apart:
        together = np.ones(len(order), bool)
    elif layout == "auto" and apart and len(tracks) == 2:
        together = _conversation(order)
    else:
        together = np.zeros(len(order), bool)
    stacked: list[Pane] = []
    if together.any():
        pair = sorted((talked + [i for i in range(len(tracks)) if i not in talked])[:2])
        a, b = tracks[pair[0]], tracks[pair[1]]
        middle = float((np.median(a.boxes[:, 0]) + np.median(b.boxes[:, 0])) / 2)
        half = OUT_H // 2
        stacked = [
            Pane(_camera(a, info, (left, top, middle, bottom), OUT_W / half, 0.32, 0.5), (0, 0, OUT_W, half)),
            Pane(_camera(b, info, (middle, top, right, bottom), OUT_W / half, 0.32, 0.45), (0, half, OUT_W, half)),
        ]

    # Both while they talk to each other, otherwise whoever talks.
    shown = np.where(together, -1, order)
    begin = 0
    for i in range(1, len(shown) + 1):
        if i < len(shown) and shown[i] == shown[begin]:
            continue
        if shown[begin] < 0:
            panes = [Pane(pane.source[begin:i], pane.target) for pane in stacked]
            yield Scene(shot.first + begin, shot.first + i, "split", panes)
        else:
            track = tracks[order[begin]]
            part = Track(track.boxes[begin:i], track.seen, window=track.window)
            camera = _camera(part, info, area, OUT_W / OUT_H, 0.17, 0.36)
            yield Scene(shot.first + begin, shot.first + i, "speaker", [Pane(camera, (0, 0, OUT_W, OUT_H))])
        begin = i


def _conversation(order: np.ndarray) -> np.ndarray:
    """Where a split screen is worth it: around the moments when the word passes from one person to the other."""
    frames = np.arange(len(order))
    together = np.ones(len(order), bool)
    for person in (0, 1):
        talks = np.flatnonzero(order == person)
        if not len(talks):
            return np.zeros(len(order), bool)
        after = np.searchsorted(talks, frames)
        since = np.where(after > 0, frames - talks[np.maximum(after - 1, 0)], len(order))
        until = np.where(after < len(talks), talks[np.minimum(after, len(talks) - 1)] - frames, len(order))
        together &= (since < 4 * FPS) | (until < 8 * FPS)
    # Leaving the split for a few seconds would only be restless.
    edges = np.flatnonzero(np.diff(together, prepend=~together[0], append=~together[-1]))
    for first, last in pairwise(edges):
        if last - first < 5 * FPS:
            together[first:last] = True
    return together


def heads(analysis: Analysis, scene: Scene, at: int, info: media.MediaInfo) -> list[tuple[float, float, float, float]]:
    """Left, top, right and bottom of every head visible at frame `at`, in output pixels, hair included."""
    shot = next((s for s in analysis.shots if s.first <= at < s.last), analysis.shots[-1])
    row = min(max(at, shot.first), shot.last - 1) - shot.first
    result = []
    for pane in scene.panes:
        left, top, width, height = pane.source[min(max(at - scene.first, 0), len(pane.source) - 1)]
        x, y, w, h = pane.target
        if scene.kind == "fit":  # the picture keeps its shape, in the middle
            scale = min(OUT_W / (width * info.width), OUT_H / (height * info.height))
            w, h = width * info.width * scale, height * info.height * scale
            x, y = (OUT_W - w) / 2, (OUT_H - h) / 2
        for track in shot.tracks:
            cx, cy, fw, fh = track.boxes[row]
            if left < cx < left + width and top < cy < top + height:
                across, down = x + (cx - left) / width * w, y + (cy - top) / height * h
                half, tall = fw / width * w / 2, fh / height * h
                result.append((across - half * 1.15, down - tall * 0.8, across + half * 1.15, down + tall * 0.55))
    return result


def _is_inset(tracks: list[Track]) -> bool:
    """A small face in a corner is a webcam over a screen recording: cropping to it would hide the screen."""
    if len(tracks) != 1:
        return False
    x, y, _, h = np.median(tracks[0].boxes, axis=0)
    return h < 0.16 and (x < 0.22 or x > 0.78) and (y < 0.3 or y > 0.7)


def _apart(tracks: list[Track], info: media.MediaInfo, area: tuple[float, float, float, float]) -> bool:
    """Whether the outer faces are too far from each other to share one vertical crop."""
    xs = [float(np.median(t.boxes[:, 0])) for t in tracks]
    width = (area[3] - area[1]) * info.height * OUT_W / OUT_H / info.width
    return max(xs) - min(xs) > 0.6 * width


def _speakers(shot: Shot) -> np.ndarray:
    """Index of the track to show in every frame: the best path through the scores when every cut has a price."""
    length = shot.last - shot.first
    if len(shot.tracks) == 1:
        return np.zeros(length, int)
    if any(t.talking is None for t in shot.tracks):  # no sound: the most prominent face
        best = max(
            range(len(shot.tracks)), key=lambda i: float(np.median(shot.tracks[i].boxes[:, 3])) * shot.tracks[i].seen
        )
        return np.full(length, best)
    scores = np.stack([np.clip(_smooth(t.talking, 0.2), -2, 2) for t in shot.tracks], axis=1)
    price = 1.6 * FPS
    total, back = scores[0].copy(), np.zeros_like(scores, int)
    for i in range(1, length):
        best = int(total.argmax())
        stay = total >= total[best] - price
        back[i] = np.where(stay, np.arange(len(total)), best)
        total = np.where(stay, total, total[best] - price) + scores[i]
    order = np.empty(length, int)
    order[-1] = int(total.argmax())
    for i in range(length - 1, 0, -1):
        order[i - 1] = back[i][order[i]]
    return order


def _shares(order: np.ndarray, shot: Shot) -> dict[int, float]:
    return {i: float((order == i).mean()) for i in range(len(shot.tracks)) if (order == i).any()}


def _camera(
    track: Track, info: media.MediaInfo, area: tuple[float, float, float, float], aspect: float, face: float, eye: float
) -> np.ndarray:
    """Crop rectangles that keep the face at height `eye`, filling `face` of the crop, inside `area`."""
    left, top, right, bottom = track.window or area
    bottom = min(bottom, area[3])
    width_px, height_px = (right - left) * info.width, (bottom - top) * info.height
    largest = min(height_px, width_px / aspect)
    # Zoom towards small faces, but never so far that the picture turns to mush.
    smallest = min(largest, max(0.55 * height_px, 500.0) if aspect < 1 else max(0.35 * height_px, 300.0))
    wanted = float(np.median(track.boxes[:, 3])) * info.height / face
    crop_h = float(np.clip(wanted, smallest, largest))
    w, h = crop_h * aspect / info.width, crop_h / info.height
    x = _path(track.boxes[:, 0], w) - w / 2
    y = _path(track.boxes[:, 1], h) - h * eye
    x, y = np.clip(x, left, right - w), np.clip(y, top, bottom - h)
    return np.stack([x, y, np.full_like(x, w), np.full_like(y, h)], axis=1)


def _path(values: np.ndarray, size: float) -> np.ndarray:
    """A tripod with a patient operator: still while the subject stays in the middle, a slow pan when it leaves."""
    slack = 0.13 * size
    low, high = np.percentile(values, [2, 98])
    if high - low <= 2 * slack:
        return np.full(len(values), (low + high) / 2)
    position = float(np.median(values[: FPS // 2 + 1]))
    held = np.empty(len(values))
    for i, value in enumerate(values):
        position = min(max(position, value - slack), value + slack)
        held[i] = position
    return _smooth(held, 0.5)
