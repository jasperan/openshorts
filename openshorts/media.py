"""Everything that talks to FFmpeg: probing, decoding to arrays, and encoding from arrays."""

import contextlib
import functools
import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

SAMPLE_RATE = 48_000


class MediaError(RuntimeError):
    """A file could not be read or written. The message is safe to show to a user."""


@dataclass(frozen=True)
class MediaInfo:
    width: int  # as displayed, after rotation
    height: int
    fps: float
    duration: float
    has_audio: bool
    hdr: bool
    matrix_tagged: bool


def require_ffmpeg() -> None:
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise MediaError(f"{' and '.join(missing)} not found. Install FFmpeg: https://ffmpeg.org/download.html")


@functools.cache
def _filters() -> str:
    return subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout


def run(args: list[str], what: str) -> subprocess.CompletedProcess:
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *args], capture_output=True)
    if result.returncode:
        raise MediaError(f"FFmpeg could not {what}: {_last_line(result.stderr)}")
    return result


def _last_line(stderr: bytes) -> str:
    lines = [line for line in stderr.decode(errors="replace").splitlines() if line.strip()]
    return lines[-1].strip() if lines else "no error output"


def probe(path: Path) -> MediaInfo:
    require_ffmpeg()
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
    )
    if result.returncode:
        raise MediaError(f"{path.name} is not a video FFmpeg can read: {_last_line(result.stderr)}")
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    video = next(
        (s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")),
        None,
    )
    if video is None:
        raise MediaError(f"{path.name} has no video track")
    duration = float(video.get("duration") or data["format"].get("duration") or 0)
    if duration <= 0:
        raise MediaError(f"{path.name} has no readable duration")

    width, height = int(video["width"]), int(video["height"])
    ratio = video.get("sample_aspect_ratio", "1:1")
    if ratio not in ("1:1", "0:1", "N/A"):
        num, den = map(int, ratio.split(":"))
        width = round(width * num / den)
    rotation = next((int(d["rotation"]) for d in video.get("side_data_list", []) if "rotation" in d), 0)
    if rotation % 180:
        width, height = height, width

    return MediaInfo(
        width=width,
        height=height,
        fps=_rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")) or 30.0,
        duration=duration,
        has_audio=any(s["codec_type"] == "audio" for s in streams),
        hdr=video.get("color_transfer") in ("smpte2084", "arib-std-b67"),
        matrix_tagged=video.get("color_space", "unknown") not in ("unknown", "reserved"),
    )


def _rate(value: str | None) -> float:
    num, _, den = (value or "0/1").partition("/")
    return float(num) / float(den or 1) if float(den or 1) else 0.0


def rational(fps: float) -> str:
    """29.97 written as FFmpeg expects it: 30000/1001."""
    exact = Fraction(round(fps * 1001), 1001) if abs(fps - round(fps)) > 0.001 else Fraction(round(fps))
    return f"{exact.numerator}/{exact.denominator}"


def even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def _to_bgr(info: MediaInfo, width: int, height: int) -> str:
    """Filter chain that yields display-ready 8-bit BT.709 pixels."""
    if info.hdr and " zscale " in _filters():
        return (
            f"zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
            f"zscale=t=bt709:m=bt709:r=tv,format=yuv420p,scale={width}:{height}:flags=bicubic:in_color_matrix=bt709"
        )
    # swscale assumes BT.601 when a file does not say, which tints untagged HD video.
    matrix = "" if info.matrix_tagged else f":in_color_matrix={'bt709' if info.height >= 720 else 'bt601'}"
    return f"scale={width}:{height}:flags=bicubic+accurate_rnd{matrix}"


def frames(
    path: Path, info: MediaInfo, start: float, duration: float, fps: float, width: int, height: int
) -> Iterator[np.ndarray]:
    """Yield BGR frames at a constant rate. Variable frame rate sources are resampled, so index / fps is the time."""
    command = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(path),
        "-an", "-sn", "-vf", f"fps={rational(fps)},{_to_bgr(info, width, height)}",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]  # fmt: skip
    size = width * height * 3
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, bufsize=size)
        count = 0
        try:
            while len(buffer := process.stdout.read(size)) == size:
                count += 1
                yield np.frombuffer(buffer, np.uint8).reshape(height, width, 3)
        finally:
            finished = process.poll() is not None or not buffer
            if not finished:
                process.kill()
            process.stdout.close()
            process.wait()
        if not count:
            errors.seek(0)
            raise MediaError(f"No frames in {path.name} at {start:.1f}s: {_last_line(errors.read())}")


def audio(path: Path, start: float, duration: float, rate: int = SAMPLE_RATE, channels: int = 2) -> np.ndarray:
    """Decode a span to float32 samples shaped (n, channels), padded with silence to the exact length."""
    result = run(
        [
            "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(path),
            "-vn", "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
            "-ac", str(channels), "-ar", str(rate), "-f", "f32le", "-",
        ],
        f"read the audio of {path.name}",
    )  # fmt: skip
    samples = np.frombuffer(result.stdout, np.float32).reshape(-1, channels)
    want = round(duration * rate)
    if len(samples) < want:
        samples = np.concatenate([samples, np.zeros((want - len(samples), channels), np.float32)])
    return samples[:want]


def loudness_filter(samples: np.ndarray, rate: int = SAMPLE_RATE, target: float = -14.0) -> str:
    """Measure once, then return a linear gain to the loudness the platforms normalise to."""
    spec = f"I={target}:TP=-1.5:LRA=11"
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-f", "f32le", "-ar", str(rate), "-ac", str(samples.shape[1]), "-i", "-",
            "-af", f"loudnorm={spec}:print_format=json", "-f", "null", "-",
        ],
        input=samples.tobytes(), capture_output=True,
    )  # fmt: skip
    text = result.stderr.decode(errors="replace")
    try:
        measured = json.loads(text[text.rindex("{") : text.rindex("}") + 1])
        if float(measured["input_i"]) < -60:  # silence: leave it alone
            return "anull"
    except (ValueError, KeyError):
        return "anull"
    return (
        f"loudnorm={spec}:linear=true:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
        f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
        f":offset={measured['target_offset']},aresample={rate}"
    )


class Encoder:
    """Pipes BGR frames into an H.264 MP4. The file appears at `path` only if every frame was encoded."""

    def __init__(
        self, path: Path, width: int, height: int, fps: float, sound: Path | None = None,
        audio_filter: str = "anull", crf: int = 19, preset: str = "fast", scale: tuple[int, int] | None = None,
    ):  # fmt: skip
        self.path = path
        self._partial = path.with_name(f".{path.stem}.partial.mp4")
        resize = f"scale={scale[0]}:{scale[1]}:flags=area:" if scale else "scale="
        self._errors = tempfile.TemporaryFile()  # noqa: SIM115 - closed in __exit__
        self._process = subprocess.Popen(
            [
                "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", rational(fps), "-i", "-",
                *(["-i", str(sound), "-map", "0:v", "-map", "1:a", "-af", audio_filter] if sound else []),
                "-vf", f"{resize}out_color_matrix=bt709:out_range=tv,format=yuv420p",
                "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE),
                "-movflags", "+faststart", str(self._partial),
            ],
            stdin=subprocess.PIPE, stderr=self._errors,
        )  # fmt: skip

    def write(self, frame: np.ndarray) -> None:
        try:
            self._process.stdin.write(frame.data if frame.flags.c_contiguous else frame.tobytes())
        except BrokenPipeError:
            self._fail()

    def _fail(self) -> None:
        self._process.wait()
        self._errors.seek(0)
        raise MediaError(f"FFmpeg could not encode {self.path.name}: {_last_line(self._errors.read())}")

    def __enter__(self) -> "Encoder":
        return self

    def __exit__(self, error, *_) -> None:
        with contextlib.suppress(BrokenPipeError):
            self._process.stdin.close()
        if error:
            self._process.kill()
        code = self._process.wait()
        try:
            if error is None:
                if code:
                    self._fail()
                self._partial.replace(self.path)
        finally:
            self._partial.unlink(missing_ok=True)
            self._errors.close()
