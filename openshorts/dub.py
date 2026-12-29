"""Replace the speech of a clip with a translation, sentence by sentence.

Translation runs on the local model. The voice is Microsoft Edge's online text-to-speech: the translated text leaves
the machine, the video and the original sound do not.
"""

import asyncio
import io
import re
import subprocess
from dataclasses import dataclass

import numpy as np

from . import llm
from .media import SAMPLE_RATE, MediaError
from .moments import LANGUAGES
from .transcript import Sentence, Word, sentences

FASTEST = 1.35  # beyond this speech sounds rushed
VOICES_GENDER = ("female", "male")
# Languages Edge has no voice for are left out, not silently read by an English voice.
TARGETS = LANGUAGES | {"fil": "Filipino"}
TARGETS.pop("tl")


@dataclass(frozen=True)
class Dubber:
    language: str
    voice: str = "female"

    def __call__(self, words: list[Word], duration: float) -> tuple[np.ndarray, list[Word]]:
        lines = sentences(words)
        if not lines:
            raise MediaError("There is no speech in this clip to translate")
        texts = _translate([line.text for line in lines], self.language)
        spoken = asyncio.run(_speak_all(texts, self.language, self.voice))
        return _lay_out(lines, spoken, duration)

    def hook(self, text: str) -> str:
        """The opening line on screen, in the language of the new voice."""
        return _translate([text], self.language)[0]


def _translate(lines: list[str], language: str) -> list[str]:
    name = TARGETS[language]
    schema = {
        "type": "object",
        "properties": {
            "lines": {
                "type": "array", "minItems": len(lines), "maxItems": len(lines), "items": {"type": "string"},
            }
        },
        "required": ["lines"],
    }  # fmt: skip
    numbered = "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
    answer = llm.ask(
        f"Translate these {len(lines)} lines of speech into natural spoken {name}. They will be read aloud over the "
        f"original video, so keep every line as short as the original. Leave a line that is already {name} as it is. "
        f"Return exactly {len(lines)} lines, in order, without numbers.\n\n{numbered}",
        schema,
    )["lines"]
    if len(answer) != len(lines) or not all(line.strip() for line in answer):
        raise llm.LLMUnavailable("The model did not translate every line")
    return [line.strip() for line in answer]


async def _speak_all(texts: list[str], language: str, gender: str) -> list[tuple[np.ndarray, list[Word]]]:
    import edge_tts

    try:
        voices = await edge_tts.list_voices()
        fitting = [v for v in voices if v["Locale"].split("-")[0] == language]
        if not fitting:
            raise MediaError(f"There is no {TARGETS[language]} voice")
        voice = next((v for v in fitting if v["Gender"].lower() == gender), fitting[0])["ShortName"]
        limit = asyncio.Semaphore(4)

        async def speak(text: str) -> tuple[np.ndarray, list[Word]]:
            async with limit:
                sound, marks = io.BytesIO(), []
                async for chunk in edge_tts.Communicate(text, voice, boundary="WordBoundary").stream():
                    if chunk["type"] == "audio":
                        sound.write(chunk["data"])
                    else:
                        start = chunk["offset"] / 1e7
                        marks.append(Word(" " + chunk["text"], start, start + chunk["duration"] / 1e7))
                return _decode(sound.getvalue(), 1.0), _restore_punctuation(marks, text)

        return list(await asyncio.gather(*(speak(t) for t in texts)))
    except (edge_tts.exceptions.EdgeTTSException, OSError) as error:
        raise MediaError(
            f"The voice service did not answer. Dubbing needs an internet connection. ({error})"
        ) from error


def _restore_punctuation(marks: list[Word], text: str) -> list[Word]:
    """The service reports bare words. Give each the punctuation that follows it in the text."""
    position = 0
    for i, mark in enumerate(marks):
        bare = mark.text.strip()
        found = text.find(bare, position)
        if found < 0:
            continue
        position = found + len(bare)
        following = text.find(marks[i + 1].text.strip(), position) if i + 1 < len(marks) else len(text)
        between = text[position : following if following >= 0 else position]
        spaced = found == 0 or text[found - 1].isspace() or not i
        lead = text[:found].strip() if not i else ""
        closing = re.match(r"\s?[^\w\s¿¡«„(\[]*", between)[0].rstrip()  # French writes a space before "?"
        mark.text = (" " if spaced else "") + lead + bare + closing
    return marks


def _decode(data: bytes, speed: float) -> np.ndarray:
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "-", "-af", f"atempo={speed:.4f}",
            "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-",
        ],
        input=data, capture_output=True,
    )  # fmt: skip
    if result.returncode or not result.stdout:
        raise MediaError("The voice service returned no sound")
    return np.frombuffer(result.stdout, np.float32).reshape(-1, 2)


def _faster(samples: np.ndarray, speed: float) -> np.ndarray:
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-i", "-",
            "-af", f"atempo={speed:.4f}", "-f", "f32le", "-",
        ],
        input=samples.tobytes(), capture_output=True, check=True,
    )  # fmt: skip
    return np.frombuffer(result.stdout, np.float32).reshape(-1, 2)


def _lay_out(
    lines: list[Sentence], spoken: list[tuple[np.ndarray, list[Word]]], duration: float
) -> tuple[np.ndarray, list[Word]]:
    """Start every sentence where the original starts. One that does not fit is sped up, by the same amount throughout."""
    lengths = [_voiced(sound) / SAMPLE_RATE for sound, _ in spoken]
    speed = _speed(lines, lengths, duration)
    track = np.zeros((round(duration * SAMPLE_RATE), 2), np.float32)
    words, free = [], 0.0
    for line, (sound, marks), length in zip(lines, spoken, lengths, strict=True):
        start = max(line.start, free)
        sound = sound[: round(length * SAMPLE_RATE)]
        if speed > 1.01:
            sound = _faster(sound, speed)
        at = round(start * SAMPLE_RATE)
        part = track[at : at + len(sound)]
        part += sound[: len(part)]
        for mark in marks:
            begin = start + mark.start / speed
            if begin < duration:
                words.append(Word(mark.text, begin, min(duration, start + mark.end / speed)))
        free = start + length / speed + 0.08
    return track, words


def _speed(lines: list[Sentence], lengths: list[float], duration: float) -> float:
    """The gentlest speed at which everything is said before the clip ends."""
    for step in range(100, round(FASTEST * 100) + 1, 5):
        speed, free = step / 100, 0.0
        for line, length in zip(lines, lengths, strict=True):
            free = max(line.start, free) + length / speed + 0.08
        if free <= duration + 0.1:
            return speed
    # Too much text even at full speed: go as fast as needed to keep the ending.
    return max(FASTEST, sum(lengths) / max(0.1, duration - lines[0].start - 0.08 * len(lines)))


def _voiced(sound: np.ndarray) -> int:
    """Length without the silence the service adds at the end."""
    loud = np.flatnonzero(np.abs(sound).max(axis=1) > 0.004)
    return int(loud[-1]) + round(0.06 * SAMPLE_RATE) if len(loud) else len(sound)
