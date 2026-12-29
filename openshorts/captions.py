"""Word-by-word captions and the opening hook, drawn with Pillow.

Drawing them here instead of through libass means the same pixels on every machine: the fonts ship with the package and
FFmpeg needs no subtitle support.
"""

import functools
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import FONTS_DIR
from .transcript import SENTENCE_END, Word

WIDTH = 1080
SAFE = 860  # the platforms put buttons over the right edge
PHRASE_GAP = 0.45
LINGER = 0.6


@dataclass(frozen=True)
class Style:
    label: str
    font: str
    weight: int
    size: int
    max_chars: int  # per caption
    max_words: int
    color: str = "#ffffff"
    active: str | None = None  # colour of the word being spoken
    box: str | None = None  # rounded box behind the word being spoken
    ahead: float = 1.0  # opacity of words not spoken yet
    stroke: int = 0
    upper: bool = False
    plate: str | None = None  # box behind the whole line
    pop: bool = False


STYLES: dict[str, Style] = {
    "marker": Style("Marker", "InterTight.ttf", 800, 78, 26, 5, box="#d9352c", stroke=5),
    "beat": Style("Beat", "Montserrat.ttf", 900, 92, 15, 3, active="#ffe14a", stroke=9, upper=True, pop=True),
    "clean": Style("Clean", "InterTight.ttf", 700, 66, 42, 8, ahead=0.6, stroke=2),
    "serif": Style("Serif", "InstrumentSerif.ttf", 400, 112, 24, 5, color="#fff6e5", active="#ffc96b", stroke=3),
    "plate": Style("Plate", "JetBrainsMono.ttf", 700, 52, 40, 7, plate="#101012", ahead=0.0),
}
STYLE_NAMES = (*STYLES, "none")


@dataclass(slots=True)
class Page:
    """Words shown together."""

    words: list[Word]
    start: float
    end: float


def pages(words: list[Word], style: Style) -> list[Page]:
    """Split speech into captions. Captions never straddle a pause or a sentence, and avoid leaving a word alone."""
    phrases: list[list[Word]] = [[]]
    for i, word in enumerate(words):
        if not word.text.strip():
            continue
        phrases[-1].append(word)
        following = words[i + 1].start if i + 1 < len(words) else word.end
        if SENTENCE_END.search(word.text.strip()) or following - word.end > PHRASE_GAP:
            phrases.append([])

    groups = [group for phrase in phrases if phrase for group in _split(phrase, style)]
    result = []
    for i, group in enumerate(groups):
        following = groups[i + 1][0].start if i + 1 < len(groups) else group[-1].end + LINGER
        result.append(Page(group, group[0].start, min(following, group[-1].end + LINGER)))
    return result


def _split(phrase: list[Word], style: Style) -> list[list[Word]]:
    """The split with the most even captions, found by trying every last caption for every prefix."""
    lengths = [len(w.text.strip()) for w in phrase]
    best: list[tuple[float, int]] = [(0.0, 0)]
    for end in range(1, len(phrase) + 1):
        options = []
        for begin in range(end - 1, max(-1, end - 1 - style.max_words), -1):
            chars = sum(lengths[begin:end]) + end - begin - 1
            if chars > style.max_chars and end - begin > 1:
                break
            empty = max(0.0, 1 - chars / style.max_chars)
            options.append((best[begin][0] + 0.15 + empty**2, begin))
        best.append(min(options))
    groups, end = [], len(phrase)
    while end:
        begin = best[end][1]
        groups.append(phrase[begin:end])
        end = begin
    return groups[::-1]


# --- Fonts ------------------------------------------------------------------------------------------------------------


@functools.lru_cache(maxsize=64)
def _font(name: str, weight: int, size: int, text_language: str = "en") -> ImageFont.FreeTypeFont:
    path = FONTS_DIR / ("InterTight.ttf" if text_language in MISSING.get(name, ()) else name)
    if fallback := _system_font(text_language):
        return ImageFont.truetype(str(fallback), size)
    font = ImageFont.truetype(str(path), size)
    try:
        axes = font.get_variation_axes()
    except OSError:  # not a variable font
        return font
    font.set_variation_by_axes([weight if axis["name"] in (b"Weight", "Weight") else axis["default"] for axis in axes])
    return font


BUNDLED_SCRIPTS = {
    "bg", "ca", "cs", "da", "de", "en", "es", "et", "eu", "fi", "fr", "gl", "hr", "hu", "id", "is", "it", "la", "lt",
    "lv", "ms", "nl", "nn", "no", "pl", "pt", "ro", "ru", "sk", "sl", "sq", "sv", "sw", "tl", "tr", "uk",
    "be", "el", "mk", "sr", "vi",
}  # fmt: skip
RIGHT_TO_LEFT = {"ar", "fa", "he", "ur", "yi"}
UNSPACED = {"ja", "zh", "yue", "th", "lo", "km", "my"}
CYRILLIC = {"be", "bg", "mk", "ru", "sr", "uk"}
# What a bundled font lacks. Inter Tight covers all of these and steps in.
MISSING = {"InstrumentSerif.ttf": CYRILLIC | {"el", "vi"}, "Montserrat.ttf": {"el"}}


@functools.cache
def _system_font(language: str) -> Path | None:
    """A bold system font for scripts the bundled fonts do not cover."""
    if language in BUNDLED_SCRIPTS:
        return None
    tag = {"zh": "zh-cn", "yue": "zh-hk"}.get(language, language)
    try:
        found = subprocess.run(
            ["fc-match", "-f", "%{file}", f"sans:bold:lang={tag}"], capture_output=True, text=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(found) if found and Path(found).suffix.lower() in (".ttf", ".otf", ".ttc") else None


# --- Drawing ----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Sprite:
    """Premultiplied colour and opacity, ready to lay over a BGR frame with its centre at (WIDTH / 2, y)."""

    color: np.ndarray
    alpha: np.ndarray


def blend(frame: np.ndarray, sprite: Sprite, center_y: float, opacity: float = 1.0) -> None:
    """Draw in place."""
    h, w = sprite.alpha.shape[:2]
    top, left = round(center_y - h / 2), (frame.shape[1] - w) // 2
    y0, y1 = max(0, top), min(frame.shape[0], top + h)
    x0, x1 = max(0, left), min(frame.shape[1], left + w)
    if y0 >= y1 or x0 >= x1:
        return
    part = (slice(y0 - top, y1 - top), slice(x0 - left, x1 - left))
    region = frame[y0:y1, x0:x1]
    region[:] = region * (1 - sprite.alpha[part] * opacity) + sprite.color[part] * opacity


def _sprite(image: Image.Image) -> Sprite:
    pixels = np.asarray(image, np.float32)
    alpha = pixels[..., 3:] / 255
    return Sprite(pixels[..., 2::-1] * alpha, alpha)


class Captioner:
    """Draws the caption for any moment of a clip. Safe to call from several threads."""

    def __init__(self, words: list[Word], style: Style, language: str = "en"):
        self.style = style
        self.language = language
        self.pages = pages(words, style)
        self._starts = np.array([p.start for p in self.pages])

    def draw(self, frame: np.ndarray, time: float, center_y: float) -> None:
        index = int(np.searchsorted(self._starts, time, side="right")) - 1
        if index < 0 or time >= self.pages[index].end:
            return
        page = self.pages[index]
        spoken = sum(w.start <= time for w in page.words) - 1
        scale = 1.0
        if self.style.pop:
            age = time - page.words[spoken].start
            scale = 1 + 0.07 * max(0.0, 1 - age / 0.12)
        blend(frame, self._render(index, spoken, round(scale, 2)), center_y)

    @functools.lru_cache(maxsize=256)  # noqa: B019 - lives as long as one render
    def _render(self, index: int, spoken: int, scale: float) -> Sprite:
        return _sprite(draw_page([w.text for w in self.pages[index].words], spoken, self.style, self.language, scale))


def arrange(texts: list[str], style: Style, language: str = "en") -> tuple[int, float, list[float], list[list[int]]]:
    """Font size, width of a space, width of every word, and the words on each line. The editor uses it too."""
    size = style.size
    while True:
        font = _font(style.font, style.weight, size, language)
        space = 0.0 if language in UNSPACED else font.getlength(" ") * (1.15 if style.box else 1.0)
        widths = [font.getlength(t) for t in texts]
        lines = _wrap(widths, space, SAFE)
        widest = max(sum(widths[i] for i in line) + space * (len(line) - 1) for line in lines)
        if widest <= SAFE or size <= 36:
            return size, space, widths, lines
        size = int(size * 0.92)


def draw_page(texts: list[str], spoken: int, style: Style, language: str = "en", scale: float = 1.0) -> Image.Image:
    texts = [display(t, style) for t in texts]
    size, space, widths, lines = arrange(texts, style, language)
    font = _font(style.font, style.weight, size, language)
    ascent, descent = font.getmetrics()
    line_height = round((ascent + descent) * 1.08)
    pad = 48
    canvas = (WIDTH, line_height * len(lines) + 2 * pad)
    shadow = Image.new("L", canvas)
    text = Image.new("RGBA", canvas)
    shadow_draw, text_draw = ImageDraw.Draw(shadow), ImageDraw.Draw(text)
    stroke = round(style.stroke * size / style.size)

    spots = []
    for row, line in enumerate(lines):
        width = sum(widths[i] for i in line) + space * (len(line) - 1)
        left, baseline = (WIDTH - width) / 2, pad + row * line_height + ascent
        offset = 0.0
        if style.plate and line[0] <= spoken:
            shown = [i for i in line if i <= spoken]
            extent = sum(widths[i] for i in shown) + space * (len(shown) - 1)
            x = left + width - extent if language in RIGHT_TO_LEFT else left
            text_draw.rounded_rectangle(
                (x - 22, baseline - ascent * 0.98, x + extent + 22, baseline + descent * 1.05), 14, style.plate
            )
        for i in line:
            x = left + width - offset - widths[i] if language in RIGHT_TO_LEFT else left + offset
            spots.append((i, x, baseline))
            offset += widths[i] + space

    cap = font.getbbox("H", anchor="ls")
    for i, x, baseline in spots:
        if style.box and i == spoken:
            grow = size * 0.16
            text_draw.rounded_rectangle(
                (x - grow, baseline + cap[1] - grow * 1.25, x + widths[i] + grow, baseline + grow * 1.45),
                size * 0.18, style.box,
            )  # fmt: skip
    for i, x, baseline in spots:
        opacity = 1.0 if i <= spoken else style.ahead
        if not opacity:
            continue
        boxed = style.box and i == spoken
        fill = style.active if style.active and i == spoken else style.color
        rgba = (*_rgb(fill), round(255 * opacity))
        if not style.plate:
            shadow_draw.text((x, baseline + 4), texts[i], 255, font, "ls", stroke_width=stroke)
        text_draw.text(
            (x, baseline), texts[i], rgba, font, "ls",
            stroke_width=0 if boxed else stroke, stroke_fill=(0, 0, 0, round(255 * opacity)),
        )  # fmt: skip

    image = Image.new("RGBA", canvas)
    if not style.plate:
        soft = shadow.filter(ImageFilter.GaussianBlur(9)).point(lambda v: min(200, int(v * 1.1)))
        image.paste((0, 0, 0, 255), mask=soft)
        image.putalpha(soft)
    image.alpha_composite(text)
    if scale != 1.0:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.BICUBIC)
    return image


def display(text: str, style: Style) -> str:
    text = text.strip()
    if style.max_words <= 5:  # big type: full stops and commas are noise, question marks are not
        text = text.rstrip(".,;:…") or text
    return text.upper() if style.upper else text


def _wrap(widths: list[float], space: float, limit: float) -> list[list[int]]:
    """One line if it fits, otherwise the two or more lines that come out most even."""
    total = sum(widths) + space * (len(widths) - 1)
    if total <= limit:
        return [list(range(len(widths)))]
    options = []
    for cut in range(1, len(widths)):
        top = sum(widths[:cut]) + space * (cut - 1)
        bottom = sum(widths[cut:]) + space * (len(widths) - cut - 1)
        if top <= limit:
            options.append((max(top, bottom), cut))
    if not options:
        return [[0]] + ([[i + 1 for i in line] for line in _wrap(widths[1:], space, limit)] if widths[1:] else [])
    longest, cut = min(options)
    if longest <= limit:
        return [list(range(cut)), list(range(cut, len(widths)))]
    cut = max(c for _, c in options)
    return [list(range(cut)), *[[i + cut for i in line] for line in _wrap(widths[cut:], space, limit)]]


def _rgb(value: str) -> tuple[int, int, int]:
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))


# --- Hook -------------------------------------------------------------------------------------------------------------


def hook_lines(text: str, language: str = "en") -> list[str]:
    font = _font("InterTight.ttf", 750, 62, language)
    words = text.split()
    widths = [font.getlength(w) for w in words]
    return [" ".join(words[i] for i in line) for line in _wrap(widths, font.getlength(" "), SAFE - 60)] if words else []


def hook_size(text: str, language: str = "en") -> tuple[float, float]:
    """Width and height of the tape in output pixels."""
    font = _font("InterTight.ttf", 750, 62, language)
    lines = hook_lines(text, language)
    return max(font.getlength(line) for line in lines) + 60, len(lines) * round(sum(font.getmetrics()) * 1.12) + 14


@functools.lru_cache(maxsize=16)
def hook_sprite(text: str, language: str = "en") -> Sprite:
    """The line that opens the clip: dark type on white tape, one strip per line."""
    font = _font("InterTight.ttf", 750, 62, language)
    lines = hook_lines(text, language)
    ascent, descent = font.getmetrics()
    step, pad = round((ascent + descent) * 1.12), 40
    canvas = (WIDTH, step * len(lines) + 2 * pad + 16)
    tape = Image.new("L", canvas)
    draw = ImageDraw.Draw(tape)
    for row, line in enumerate(lines):
        half = font.getlength(line) / 2 + 30
        top = pad + row * step
        draw.rounded_rectangle((WIDTH / 2 - half, top, WIDTH / 2 + half, top + step + 14), 20, 255)
    image = Image.new("RGBA", canvas)
    shadow = tape.filter(ImageFilter.GaussianBlur(14)).point(lambda v: int(v * 0.35))
    image.paste((0, 0, 0, 255), mask=shadow)
    image.putalpha(shadow)
    image.paste((255, 255, 255, 255), mask=tape)
    draw = ImageDraw.Draw(image)
    for row, line in enumerate(lines):
        draw.text((WIDTH / 2, pad + row * step + 9 + ascent), line, "#111113", font, "ms")
    return _sprite(image)


# --- Sidecar ----------------------------------------------------------------------------------------------------------


def srt(words: list[Word]) -> str:
    """Plain subtitles for the platforms' own caption upload."""
    blocks = []
    for number, page in enumerate(pages(words, STYLES["clean"]), 1):
        text = "".join(w.text for w in page.words).strip()
        blocks.append(f"{number}\n{_stamp(page.start)} --> {_stamp(page.end)}\n{text}\n")
    return "\n".join(blocks)


def _stamp(seconds: float) -> str:
    total = max(0, round(seconds * 1000))
    return f"{total // 3_600_000:02d}:{total // 60_000 % 60:02d}:{total // 1000 % 60:02d},{total % 1000:03d}"
