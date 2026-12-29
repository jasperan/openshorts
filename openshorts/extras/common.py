"""What the optional tools share: keys, fetching from the web without reaching this network, and image checks."""

import importlib
import io
import ipaddress
import json
import os
import re
import socket
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import BinaryIO
from urllib.parse import urljoin

import httpx
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

from ..media import MediaError

IMAGE_LIMIT = 20_000_000
IMAGE_PIXELS = 50_000_000
IMAGE_SIDE = 2048
VIDEO_LIMIT = 500_000_000
REDIRECTS = 5
GLOBAL_V6 = ipaddress.ip_network("2000::/3")

KEYS = {
    "gemini": ("GEMINI_API_KEY", "Gemini"),
    "fal": ("FAL_KEY", "fal.ai"),
    "elevenlabs": ("ELEVENLABS_API_KEY", "ElevenLabs"),
}


def cloud(module: str) -> ModuleType:
    """Import a module of the `cloud` extra, or say how to get it."""
    try:
        return importlib.import_module(module)
    except ImportError as error:
        raise MediaError('Install the cloud extra: pip install "openshorts[cloud]".') from error


def key(name: str, header: str) -> str:
    """The key the browser sent, or the one in the server's environment."""
    variable, label = KEYS[name]
    value = header.strip() or os.environ.get(variable, "").strip()
    if not value:
        raise MediaError(f"The {label} key is missing. Add it in Settings or set {variable} on the server.")
    if not value.isascii() or not value.isprintable():
        raise MediaError(f"The {label} key contains characters that do not belong in a key.")
    return value


# --- Ids and files ----------------------------------------------------------------------------------------------------


def new_id() -> str:
    return uuid.uuid4().hex


def is_id(value: str) -> bool:
    return re.fullmatch(r"[0-9a-f]{32}", value) is not None


def inside(folder: Path, *parts: str) -> Path:
    """An existing file under `folder`. The parts come from a request, so anything that leads elsewhere is a 404."""
    folder = folder.resolve()
    try:
        path = folder.joinpath(*parts).resolve()
        if path.is_relative_to(folder) and path.is_file():
            return path
    except (OSError, ValueError):  # too long, or a null byte
        pass
    raise HTTPException(404, "No such file")


def write_json(path: Path, data: object) -> None:
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    partial.replace(path)


# --- HTTP -------------------------------------------------------------------------------------------------------------


def client(timeout: float | httpx.Timeout = 60) -> httpx.Client:
    """Proxy settings are ignored: a proxy would resolve names again, after they were checked."""
    return httpx.Client(timeout=timeout, trust_env=False)


def reason(response: httpx.Response) -> str:
    """The short explanation in a provider's error answer. The whole answer is never shown or logged."""
    try:
        data = response.json()
    except ValueError:
        return f"error {response.status_code}"
    for name in ("detail", "message", "error", "msg"):
        while isinstance(data, list) and data:
            data = data[0]
        if isinstance(data, dict) and data.get(name):
            data = data[name]
    return data[:200] if isinstance(data, str) else f"error {response.status_code}"


def check_public(url: httpx.URL | str) -> str:
    """The address to connect to for this URL. Raises unless every address of its host is on the public internet."""
    try:
        url = httpx.URL(url)
    except (httpx.InvalidURL, TypeError) as error:
        raise MediaError("That is not a valid link") from error
    if url.scheme not in ("http", "https") or not url.host:
        raise MediaError("Only http and https links are allowed")
    if url.userinfo:
        raise MediaError("Links with a user name or password are not allowed")
    try:
        found = socket.getaddrinfo(url.raw_host.decode(), url.port or 0, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise MediaError(f"{url.host} was not found") from error
    addresses = [ipaddress.ip_address(entry[4][0].partition("%")[0]) for entry in found]
    if not addresses or not all(map(_public, addresses)):
        raise MediaError(f"{url.host} is not on the public internet, so it is not fetched")
    return str(min(addresses, key=lambda a: a.version))


def _public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if address.version == 6 and (address not in GLOBAL_V6 or address.sixtofour or address.teredo):
        return False  # everything outside 2000::/3, and the ranges that wrap an IPv4 address
    return address.is_global and not address.is_multicast and not address.is_reserved


@contextmanager
def _open(url: str, seconds: float) -> Iterator[tuple[httpx.Response, str]]:
    """GET a public URL. Every redirect is checked again, and the connection goes to the address that was checked."""
    with client(20) as http:
        for _ in range(REDIRECTS + 1):
            address = check_public(url)
            target = httpx.URL(url)
            request = http.build_request(
                "GET", target.copy_with(host=address), timeout=min(20, seconds),
                headers={"Host": target.netloc.decode(), "User-Agent": "Mozilla/5.0 (compatible; OpenShorts)"},
                extensions={"sni_hostname": target.raw_host.decode()},
            )  # fmt: skip
            try:
                response = http.send(request, stream=True)
            except httpx.HTTPError as error:
                raise MediaError(f"{target.host} did not answer") from error
            try:
                if response.has_redirect_location:
                    url = urljoin(url, response.headers["location"])
                    continue
                if response.is_error:
                    raise MediaError(f"{target.host} answered {response.status_code}")
                yield response, url
                return
            except httpx.HTTPError as error:
                raise MediaError(f"The connection to {target.host} broke") from error
            finally:
                response.close()
    raise MediaError("That link redirects too many times")


def _copy(response: httpx.Response, out: BinaryIO, limit: int, seconds: float) -> None:
    deadline, size = time.monotonic() + seconds, 0
    for chunk in response.iter_bytes(65_536):
        size += len(chunk)
        if size > limit:
            raise MediaError(f"The file at {response.request.headers['host']} is larger than {limit / 1e6:g} MB")
        if time.monotonic() > deadline:
            raise MediaError(f"{response.request.headers['host']} is too slow")
        out.write(chunk)


def fetch(url: str, limit: int, seconds: float = 60) -> tuple[bytes, str, str]:
    """Body, content type and final URL of a public address."""
    with _open(url, seconds) as (response, final):
        body = io.BytesIO()
        _copy(response, body, limit, seconds)
        return body.getvalue(), response.headers.get("content-type", ""), final


def download(url: str, path: Path, limit: int = VIDEO_LIMIT, seconds: float = 600) -> Path:
    """Save a public file. It appears at `path` only when it is complete."""
    partial = path.with_name(f".{path.name}.partial")
    try:
        with _open(url, seconds) as (response, _), partial.open("wb") as out:
            _copy(response, out, limit, seconds)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


# --- Images -----------------------------------------------------------------------------------------------------------


def uploaded_image(file: UploadFile) -> Image.Image:
    return read_image(file.file.read(IMAGE_LIMIT + 1))


def read_image(data: bytes) -> Image.Image:
    """Decode an image from outside. The result is upright RGB without metadata, at most 2048 pixels on a side."""
    if len(data) > IMAGE_LIMIT:
        raise MediaError(f"The image is larger than {IMAGE_LIMIT / 1e6:g} MB")
    try:
        image = Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP"))
        if image.width * image.height > IMAGE_PIXELS:
            raise MediaError("The image has too many pixels. 50 megapixels is the most.")
        image.load()
        image = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise MediaError("That is not an image this can read. Send a PNG, JPEG or WebP file.") from error
    if min(image.size) < 64:
        raise MediaError("The image is too small")
    image.thumbnail((IMAGE_SIDE, IMAGE_SIDE), Image.Resampling.LANCZOS)
    clean = Image.new("RGB", image.size)  # a fresh image, so no metadata is written back
    clean.paste(image)
    return clean


def save_jpeg(image: Image.Image, path: Path) -> Path:
    partial = path.with_name(f".{path.name}.partial")
    image.save(partial, "JPEG", quality=92, optimize=True)
    partial.replace(path)
    return path


# --- Gemini -----------------------------------------------------------------------------------------------------------


def gemini(api_key: str, model: str, contents: list, **config):
    """One Gemini call. Refusals and outages become a MediaError with Google's own sentence."""
    genai, types, errors = cloud("google.genai"), cloud("google.genai.types"), cloud("google.genai.errors")
    with genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=180_000)) as session:
        try:
            return session.models.generate_content(
                model=model, contents=contents, config=types.GenerateContentConfig(**config)
            )
        except errors.APIError as error:
            raise MediaError(f"Gemini refused: {(error.message or f'error {error.code}')[:200]}") from error
        except httpx.HTTPError as error:
            raise MediaError("Gemini did not answer") from error
