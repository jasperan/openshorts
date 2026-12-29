"""A script to a finished vertical video: actor picture, voice, talking head, b-roll pictures, captions.

Models: FLUX.2 [pro] for pictures, ElevenLabs Multilingual v2 for the voice. The talking head comes from Kling AI
Avatar v2 Standard ("premium"), or from MiniMax Hailuo 2.3 Fast plus VEED Lipsync ("lowcost"). Every paid result is
saved first, so a second attempt pays only for what is missing.
"""

import logging
import math
import mimetypes
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image

from .. import captions, media
from ..media import MediaError
from ..reframe import OUT_H, OUT_W
from ..render import CAPTION_Y, HOOK_SECONDS, HOOK_Y, output_fps
from ..transcript import Word, transcribe
from .common import IMAGE_LIMIT, client, download, fetch, read_image, reason, save_jpeg
from .ugc_script import BROLL, Script

FAL = "https://queue.fal.run"
FAL_UPLOAD = "https://rest.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3"
ELEVENLABS = "https://api.elevenlabs.io"

FLUX = "fal-ai/flux-2-pro"
KLING = "fal-ai/kling-video/ai-avatar/v2/standard"
HAILUO = "fal-ai/minimax/hailuo-2.3-fast/standard/image-to-video"
LIPSYNC = "veed/lipsync"
VOICE = "eleven_multilingual_v2"

ACTOR_SIZE = {"width": 752, "height": 1344}  # just under one megapixel, where the price steps up
BROLL_SIZE = {"width": 1088, "height": 1920}

# List prices in US dollars, December 2026.
ACTOR_PRICE = 0.03
BROLL_PRICE = 0.045
VOICE_PRICE = 0.08 / 1000  # per character
KLING_PRICE = 0.0562  # per second
HAILUO_PRICE = 0.19  # per 6 second video
LIPSYNC_PRICE = 0.40 / 60  # per second
CHARACTERS_PER_SECOND = 15

log = logging.getLogger(__name__)

Report = Callable[[str, str], None]  # stage, message


def estimate(*, characters: int, broll: int, mode: str, new_actor: bool, seconds: float | None = None) -> dict:
    """What the calls of one video cost at list price. The invoice depends on the user's plans."""
    seconds = seconds or characters / CHARACTERS_PER_SECOND
    items = [("Actor picture (FLUX.2 pro)", ACTOR_PRICE)] if new_actor else []
    items.append(("Voice (ElevenLabs)", characters * VOICE_PRICE))
    if mode == "premium":
        items.append(("Talking head (Kling Avatar v2)", seconds * KLING_PRICE))
    else:
        items += [("Movement (Hailuo 2.3 Fast)", HAILUO_PRICE), ("Lip sync (VEED)", seconds * LIPSYNC_PRICE)]
    if broll:
        items.append((f"{broll} b-roll pictures (FLUX.2 pro)", broll * BROLL_PRICE))
    return {
        "items": [{"label": label, "usd": round(usd, 3)} for label, usd in items],
        "total": round(sum(usd for _, usd in items), 2),
        "seconds": round(seconds, 1),
    }


# --- Providers --------------------------------------------------------------------------------------------------------


def _fal(model: str, arguments: dict, key: str, timeout: float = 900) -> dict:
    """Queue a request at fal.ai and wait for its result."""
    headers = {"Authorization": f"Key {key}"}
    with client(60) as http:
        job = _json(_request(http, "POST", f"{FAL}/{model}", "fal.ai", headers=headers, json=arguments), "fal.ai")
        deadline, failures = time.monotonic() + timeout, 0
        while time.monotonic() < deadline:
            try:
                response = http.get(job["status_url"], headers=headers)
                response.raise_for_status()
                state = _json(response, "fal.ai")
                failures = 0
            except httpx.HTTPError as error:  # the job goes on without us, so a few lost answers do not matter
                failures += 1
                if failures == 10:
                    raise MediaError("fal.ai stopped answering") from error
                state = {}
            if state.get("status") == "COMPLETED":
                if state.get("error"):
                    raise MediaError(f"fal.ai could not finish {model}: {str(state['error'])[:200]}")
                result = _request(http, "GET", job["response_url"], "fal.ai", headers=headers)
                return _json(result, "fal.ai")
            time.sleep(3)
    raise MediaError(f"fal.ai did not finish {model} in {timeout / 60:g} minutes")


def _request(http: httpx.Client, method: str, url: str, name: str, **options) -> httpx.Response:
    try:
        response = http.request(method, url, **options)
    except httpx.HTTPError as error:
        raise MediaError(f"{name} did not answer") from error
    if not response.is_success:
        raise MediaError(f"{name} refused: {reason(response)}")
    return response


def _json(response: httpx.Response, name: str) -> dict:
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise MediaError(f"{name} sent an answer this does not understand")
    return data


def _result_url(result: dict, kind: str) -> str:
    """The file in a fal.ai answer: {"video": {"url"}} or {"images": [{"url"}]}."""
    try:
        return result["images"][0]["url"] if kind == "images" else result[kind]["url"]
    except (KeyError, IndexError, TypeError) as error:
        raise MediaError("fal.ai finished without a file") from error


def _upload(path: Path, key: str) -> str:
    """Hand a file to fal.ai and return the address its models can read it from."""
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    with client(httpx.Timeout(60, read=300)) as http, path.open("rb") as file:
        ticket = _json(
            _request(
                http, "POST", FAL_UPLOAD, "fal.ai", headers={"Authorization": f"Key {key}"},
                json={"file_name": path.name, "content_type": kind},
            ),
            "fal.ai",
        )  # fmt: skip
        headers = {"Content-Type": kind, "Content-Length": str(path.stat().st_size)}
        _request(http, "PUT", ticket["upload_url"], "fal.ai", content=file, headers=headers)
    return ticket["file_url"]


def _picture(prompt: str, size: dict, key: str) -> Image.Image:
    result = _fal(FLUX, {"prompt": prompt, "image_size": size}, key, timeout=300)
    return read_image(fetch(_result_url(result, "images"), IMAGE_LIMIT)[0])


def actor_picture(description: str, key: str, product: str = "") -> Image.Image:
    doing = f"holding {product} and showing it to the camera" if product else "sitting at a desk at home"
    prompt = (
        f"Vertical phone video still of {description}. Looking at the camera, {doing}. Head and shoulders in frame, "
        "face fully visible, relaxed expression, soft room light."
    )
    return _picture(prompt, ACTOR_SIZE, key)


def voices(key: str) -> list[dict]:
    """The voices in the user's ElevenLabs account."""
    with client(30) as http:
        response = _request(
            http, "GET", f"{ELEVENLABS}/v2/voices?page_size=100", "ElevenLabs", headers={"xi-api-key": key}
        )
    return [
        {
            "voice_id": voice["voice_id"], "name": voice.get("name") or "Unnamed", "category": voice.get("category") or "",
            "labels": voice.get("labels") or {}, "preview_url": voice.get("preview_url") or "",
        }
        for voice in _json(response, "ElevenLabs").get("voices", [])
    ]  # fmt: skip


def _speak(text: str, voice_id: str, key: str, path: Path) -> None:
    body = {
        "text": text,
        "model_id": VOICE,
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "style": 0.4, "use_speaker_boost": True},
    }
    with client(180) as http:
        response = _request(
            http, "POST", f"{ELEVENLABS}/v1/text-to-speech/{voice_id}", "ElevenLabs", headers={"xi-api-key": key},
            json=body,
        )  # fmt: skip
    partial = path.with_name(f".{path.name}.partial")
    partial.write_bytes(response.content)
    partial.replace(path)


MOVEMENT = "Person talking to the camera, small head movements, natural blinking, eye contact, soft room light."


def _talking_head(actor: Path, voice: Path, mode: str, key: str, path: Path) -> None:
    if mode == "premium":
        arguments = {"image_url": _upload(actor, key), "audio_url": _upload(voice, key), "prompt": MOVEMENT}
        result = _fal(KLING, arguments, key, timeout=1800)
    else:
        motion = path.with_name("motion.mp4")
        if not motion.exists():
            moving = _fal(HAILUO, {"image_url": _upload(actor, key), "prompt": MOVEMENT, "duration": "6"}, key)
            download(_result_url(moving, "video"), motion)
        arguments = {"video_url": _upload(motion, key), "audio_url": _upload(voice, key)}
        result = _fal(LIPSYNC, arguments, key, timeout=1800)
    download(_result_url(result, "video"), path)


# --- The whole video --------------------------------------------------------------------------------------------------


def make(
    folder: Path, script: Script, *, fal_key: str, elevenlabs_key: str, voice_id: str, actor_description: str,
    mode: str, new_actor: bool, report: Report,
) -> dict:  # fmt: skip
    """Write video.mp4 in `folder`. Returns its length and cost estimate.

    `new_actor` is false when the user picked the presenter, and then actor.jpg is already in the folder.
    """
    media.require_ffmpeg()
    actor, voice, head, out = (folder / name for name in ("actor.jpg", "voice.mp3", "head.mp4", "video.mp4"))
    text = script.narration()

    report("assets", "Making the voice" if actor.exists() else "Making the actor picture and the voice")
    with ThreadPoolExecutor(2) as pool:
        tasks = []
        if not actor.exists():
            description = actor_description or script.actor_description or "an adult in casual clothes"
            tasks.append(pool.submit(lambda: save_jpeg(actor_picture(description, fal_key), actor)))
        if not voice.exists():
            tasks.append(pool.submit(_speak, text, voice_id, elevenlabs_key, voice))
        for task in tasks:
            task.result()
    seconds = _length(voice)

    if not head.exists():
        report("head", "Making the talking head. This usually takes 2 to 5 minutes.")
        _talking_head(actor, voice, mode, fal_key, head)

    report("broll", "Making the b-roll pictures")
    wanted = [(i, s.broll_prompt) for i, s in enumerate(script.segments) if i in BROLL and s.broll_prompt]
    with ThreadPoolExecutor(2) as pool:
        made = list(pool.map(lambda item: _broll(folder, *item, fal_key, report), wanted))
    pictures = {i: path for (i, _), path in zip(wanted, made, strict=True) if path}

    report("compose", "Adding captions and writing the video")
    words = transcribe(voice, seconds, script.language).words
    spans = segment_spans([s.narration for s in script.segments], words, seconds)
    compose(head, voice, seconds, [(path, *spans[i]) for i, path in pictures.items()], words, script, out)
    cost = estimate(characters=len(text), broll=len(pictures), mode=mode, new_actor=new_actor, seconds=seconds)
    return {"duration": round(seconds, 2), "cost_estimate": cost}


def _broll(folder: Path, index: int, prompt: str, key: str, report: Report) -> Path | None:
    path = folder / f"broll_{index}.jpg"
    if path.exists():
        return path
    try:
        return save_jpeg(_picture(f"{prompt}. Natural light, shallow depth of field, no text.", BROLL_SIZE, key), path)
    except MediaError as error:  # the presenter stays on screen instead
        report("broll", f"One b-roll picture is left out: {error}")
        return None


def _length(path: Path) -> float:
    media.require_ffmpeg()
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )  # fmt: skip
    try:
        return float(result.stdout)
    except ValueError as error:
        path.unlink(missing_ok=True)  # so the next attempt makes it again
        raise MediaError("ElevenLabs returned sound that cannot be read") from error


def segment_spans(narrations: list[str], words: list[Word], seconds: float) -> list[tuple[float, float]]:
    """When each segment is spoken. The share of the text each one has tells which spoken word starts it."""
    lengths = [max(1, len(text.split())) for text in narrations]
    total, before, starts = sum(lengths), 0, []
    for length in lengths:
        share = before / total
        index = round(share * len(words))
        starts.append(words[index].start if index < len(words) and before else share * seconds)
        before += length
    return list(zip(starts, [*starts[1:], seconds], strict=True))


def compose(
    head: Path, voice: Path, seconds: float, pictures: list[tuple[Path, float, float]], words: list[Word],
    script: Script, out: Path,
) -> None:  # fmt: skip
    """Presenter, pictures over it while they are spoken about, captions, and the hook on top at the start."""
    info = media.probe(head)
    fps = output_fps(info)
    scale = max(OUT_W / info.width, OUT_H / info.height)
    width, height = (
        max(least, media.even(size * scale)) for size, least in ((info.width, OUT_W), (info.height, OUT_H))
    )
    left, top = (width - OUT_W) // 2, (height - OUT_H) // 3  # keep more of the top, where the face is
    stills = [(_cover(path), start, end) for path, start, end in pictures]
    captioner = captions.Captioner(words, captions.STYLES["marker"], script.language)
    hook = captions.hook_sprite(script.hook_text, script.language) if script.hook_text.strip() else None
    gain = media.loudness_filter(media.audio(voice, 0, seconds))

    frames = media.frames(head, info, 0, seconds + 0.5, fps, width, height)
    frame = None
    with media.Encoder(out, OUT_W, OUT_H, fps, voice, gain) as encoder:
        for index in range(math.ceil(seconds * fps)):
            at = index / fps
            frame = next(frames, frame)  # hold the last picture if the head ends before the voice
            still = next((s for s in stills if s[1] <= at < s[2]), None)
            if still:
                picture = _zoom(still[0], (at - still[1]) / (still[2] - still[1]))
            else:
                picture = frame[top : top + OUT_H, left : left + OUT_W].copy()
            captioner.draw(picture, at, OUT_H * CAPTION_Y)
            if hook and at < HOOK_SECONDS:
                shown = min(1.0, at / 0.18 + 0.4, (HOOK_SECONDS - at) / 0.2)
                captions.blend(picture, hook, OUT_H * HOOK_Y, shown)
            encoder.write(picture)
    frames.close()


def _cover(path: Path) -> np.ndarray:
    """The picture scaled and cropped to fill the frame."""
    image = cv2.imread(str(path))
    h, w = image.shape[:2]
    scale = max(OUT_W / w, OUT_H / h)
    matrix = np.array([[scale, 0, (OUT_W - w * scale) / 2], [0, scale, (OUT_H - h * scale) / 2]])
    return cv2.warpAffine(image, matrix, (OUT_W, OUT_H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _zoom(image: np.ndarray, progress: float) -> np.ndarray:
    scale = 1 + 0.1 * progress
    matrix = np.array([[scale, 0, OUT_W / 2 * (1 - scale)], [0, scale, OUT_H / 2 * (1 - scale)]])
    return cv2.warpAffine(image, matrix, (OUT_W, OUT_H), flags=cv2.INTER_LINEAR)
