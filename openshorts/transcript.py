"""Speech to timed words, and words to sentences."""

import contextlib
import ctypes
import functools
import importlib.util
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import media
from .config import settings

SENTENCE_END = re.compile(r"[.!?…。！？]['\"”’)\]]*$")
ABBREVIATION = re.compile(r"\b(?:[A-Z]|Mr|Mrs|Ms|Dr|Prof|St|vs|etc|Sr|Jr|No|U\.S|e\.g|i\.e)\.$")
UNSPACED = {"zh", "ja", "th", "lo", "km", "my", "yue"}  # written without spaces between words
PAUSE = 1.0  # a silence this long ends a sentence even without punctuation
MAX_SENTENCE_WORDS = 45


# Whisper copies the manner of its prompt. Without one it drops the full stops from long answers, and clips are cut
# on full stops: these lines bring most of them back.
PUNCTUATED = {
    "en": "Well, yes. So, what happened next? It worked, and then we left.",
    "es": "Bueno, sí. Entonces, ¿qué pasó después? Funcionó, y nos fuimos.",
    "fr": "Eh bien, oui. Alors, que s'est-il passé ensuite ? Ça a marché, et on est partis.",
    "de": "Nun, ja. Also, was ist dann passiert? Es hat funktioniert, und wir sind gegangen.",
    "it": "Beh, sì. Allora, cosa è successo dopo? Ha funzionato, e siamo andati via.",
    "pt": "Bem, sim. Então, o que aconteceu depois? Funcionou, e fomos embora.",
}


@dataclass(slots=True)
class Word:
    """One spoken word. `text` keeps the leading space Whisper gives it, so words join without guessing spaces."""

    text: str
    start: float
    end: float


@dataclass(slots=True)
class Transcript:
    language: str
    words: list[Word]

    def between(self, start: float, end: float) -> list[Word]:
        """Words whose middle lies in the span."""
        return [w for w in self.words if start <= (w.start + w.end) / 2 < end]

    def to_dict(self) -> dict:
        return {
            "language": self.language,
            "words": [[w.text, round(w.start, 3), round(w.end, 3)] for w in self.words],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Transcript":
        return cls(data["language"], [Word(*word) for word in data["words"]])


@dataclass(slots=True)
class Sentence:
    text: str
    start: float
    end: float
    first: int  # index of the first word in the transcript
    last: int


def join(words: Iterable[Word]) -> str:
    return "".join(w.text for w in words).strip()


def sentences(words: list[Word]) -> list[Sentence]:
    result: list[Sentence] = []

    def close(first: int, last: int) -> int:
        group = words[first : last + 1]
        result.append(Sentence(join(group), group[0].start, group[-1].end, first, last))
        return last + 1

    first = 0
    for i, word in enumerate(words):
        if i < first:
            continue
        gap = words[i + 1].start - word.end if i + 1 < len(words) else PAUSE
        text = word.text.strip()
        if (SENTENCE_END.search(text) and not ABBREVIATION.search(text)) or gap >= PAUSE:
            first = close(first, i)
        elif i - first + 1 >= MAX_SENTENCE_WORDS:
            # Whisper sometimes leaves out punctuation. Break where the speaker took the longest breath.
            breath = max(range(first + 10, i), key=lambda k: words[k + 1].start - words[k].end)
            first = close(first, breath)
    return result


@functools.cache
def _cuda() -> bool:
    """Whether CTranslate2 can really run on the GPU. It needs CUDA libraries that pip installs outside the linker path."""
    import ctranslate2

    if not ctranslate2.get_cuda_device_count():
        return False
    for package in ("nvidia.cublas.lib", "nvidia.cudnn.lib"):
        try:
            spec = importlib.util.find_spec(package)
        except ModuleNotFoundError:
            continue
        for folder in spec.submodule_search_locations or [] if spec else []:
            for library in sorted(Path(folder).glob("lib*.so*")):
                with contextlib.suppress(OSError):
                    ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)
    try:
        ctypes.CDLL("libcublas.so.12")
        ctypes.CDLL("libcudnn.so.9")
    except OSError:
        return False
    return True


def whisper_choice() -> tuple[str, str]:
    """(model, device) that will be used."""
    device = "cuda" if _cuda() else "cpu"
    model = settings.whisper_model
    if model == "auto":
        model = "large-v3-turbo" if device == "cuda" else "small"
    return model, device


def _model(name: str, device: str):
    from faster_whisper import WhisperModel

    return WhisperModel(
        name, device=device, compute_type="float16" if device == "cuda" else "int8",
        cpu_threads=min(8, os.cpu_count() or 4),
    )  # fmt: skip


def transcribe(
    path: Path, duration: float, language: str | None = None, progress: Callable[[float], None] = lambda _: None,
    notify: Callable[[str], None] = lambda _: None,
) -> Transcript:  # fmt: skip
    name, device = whisper_choice()
    try:
        return _transcribe(name, device, path, duration, language, progress)
    except RuntimeError as error:
        if device != "cuda" or "memory" not in str(error):
            raise
        notify("The GPU has no free memory. Transcribing on the CPU instead.")
        name = "small" if settings.whisper_model == "auto" else name
        return _transcribe(name, "cpu", path, duration, language, progress)


def _transcribe(
    name: str, device: str, path: Path, duration: float, language: str | None, progress: Callable[[float], None]
) -> Transcript:
    sound = media.audio(path, 0, duration, 16_000, 1)[:, 0]
    # The model is dropped after each file: Ollama needs the memory next.
    model = _model(name, device)
    language = language or model.detect_language(sound, vad_filter=True, language_detection_segments=4)[0]
    # Every window starts fresh, so one bad guess cannot spread through an hour of video.
    segments, _ = model.transcribe(
        sound, language=language, word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 700}, condition_on_previous_text=False,
        hotwords=PUNCTUATED.get(language), hallucination_silence_threshold=2.0,
    )  # fmt: skip
    words: list[Word] = []
    spaced = language not in UNSPACED
    for segment in segments:
        for w in segment.words or []:
            if spaced and words and not w.word.startswith(" "):  # "long" + "-term" is one word
                words[-1].text += w.word
                words[-1].end = float(max(w.end, words[-1].end))
                continue
            start = max(w.start, words[-1].end) if words else w.start
            words.append(Word(w.word, float(start), float(max(w.end, start + 0.02))))
        progress(min(1.0, segment.end / duration))
    return Transcript(language, words)
