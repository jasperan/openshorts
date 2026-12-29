"""Choosing which parts of a transcript to cut.

The model never sees or returns a timestamp to cut on. It picks numbered sentences, so every clip starts at the
first word of a sentence and ends at the last word of one. The whole transcript is read, in overlapping windows.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from . import llm
from .transcript import SENTENCE_END, Sentence, Transcript, Word, join, sentences

WINDOW_CHARS = 9000
OVERLAP_SENTENCES = 8
CRITERIA = ("hook", "payoff", "standalone")


@dataclass(slots=True)
class Moment:
    start: float
    end: float
    score: int  # 0 to 100
    reason: str
    criteria: dict[str, int] = field(default_factory=dict)  # each 1 to 10
    title: str = ""
    hook: str = ""
    description: str = ""
    hashtags: list[str] = field(default_factory=list)
    picked_by: str = "rules"  # or "model"


def clip_count(duration: float) -> int:
    """How many clips to aim for when the user does not say."""
    return max(1, min(12, round(duration / 150)))


def find(
    transcript: Transcript, duration: float, *, count: int = 0, min_length: float = 15, max_length: float = 60,
    topic: str = "", use_llm: bool = True, progress: Callable[[float], None] = lambda _: None,
    notify: Callable[[str], None] = lambda _: None,
) -> list[Moment]:  # fmt: skip
    """The best moments, best first. Falls back to rules when the model cannot be used, and says so."""
    lines = sentences(transcript.words)
    if not lines:
        return []
    count = count or clip_count(duration)
    spoken = lines[-1].end - lines[0].start
    if spoken <= max_length and spoken < min_length * 2:
        picks = [Moment(lines[0].start, lines[-1].end, 100, "The recording is already short enough to be one clip.")]
        return _write(picks, transcript, use_llm, notify)

    if use_llm:
        try:
            llm.require()
            candidates = _ask_model(lines, min_length, max_length, topic, progress)
            picks = _best(candidates, count)
            if picks:
                return _write(picks, transcript, True, notify)
            notify("The model found nothing usable. Picking moments by rules instead.")
        except llm.LLMUnavailable as error:
            notify(f"{error}. Picking moments by rules instead.")
    picks = _best(_by_rules(lines, min_length, max_length, topic), count)
    return _write(picks, transcript, False, notify)


# --- With the model ---------------------------------------------------------------------------------------------------

PICK_SCHEMA = {
    "type": "object",
    "properties": {
        "moments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "first": {"type": "integer"},
                    "last": {"type": "integer"},
                    "reason": {"type": "string"},
                    **{name: {"type": "integer", "minimum": 1, "maximum": 10} for name in CRITERIA},
                },
                "required": ["first", "last", "reason", *CRITERIA],
            },
        }
    },
    "required": ["moments"],
}

PICK_PROMPT = """You edit long recordings into short vertical videos. Below is part of a transcript. Each line is one \
sentence: its number, when it starts, and the words.

Pick up to {want} passages that work as a short video on their own. Each one runs from sentence `first` to sentence \
`last` and lasts {min_length:.0f} to {max_length:.0f} seconds.{topic}

A good passage opens on a line that makes a stranger stop: a question, a claim, a surprise, the start of a story. It \
ends when the thought is finished, on the answer or the punchline. It makes sense without the rest of the recording, \
so do not open on "and", "so", "he" or "that" when the listener cannot know what it points to. Skip greetings, \
introductions, sponsor messages, housekeeping and thank-yous.

For each passage give a 1 to 10 mark, and use the whole range. Most passages deserve a 4 to 6:
- hook: would the first sentence alone stop someone scrolling?
- payoff: does the ending land?
- standalone: is it clear without context?
In `reason`, say in one short plain sentence what is said in the passage. Write "the speaker", not names.

Transcript:
{lines}
"""


def _windows(lines: list[Sentence]) -> list[tuple[int, int]]:
    result, first, size = [], 0, 0
    for i, line in enumerate(lines):
        size += len(line.text) + 14
        if size >= WINDOW_CHARS and i + 1 < len(lines):
            result.append((first, i + 1))
            first = max(first + 1, i + 1 - OVERLAP_SENTENCES)
            size = sum(len(s.text) + 14 for s in lines[first : i + 1])
    result.append((first, len(lines)))
    return result


def _ask_model(
    lines: list[Sentence], min_length: float, max_length: float, topic: str, progress: Callable[[float], None]
) -> list[Moment]:
    found: list[Moment] = []
    windows = _windows(lines)
    for done, (first, last) in enumerate(windows):
        span = lines[last - 1].end - lines[first].start
        prompt = PICK_PROMPT.format(
            want=max(2, min(6, math.ceil(span / 100))), min_length=min_length, max_length=max_length,
            topic=f"\nOnly pick passages about: {topic}." if topic else "",
            lines="\n".join(f"{i} [{_clock(lines[i].start)}] {lines[i].text}" for i in range(first, last)),
        )  # fmt: skip
        for item in llm.ask(prompt, PICK_SCHEMA)["moments"]:
            a, b = sorted((item["first"], item["last"]))
            span_ids = _fit(lines, max(first, a), min(last - 1, b), min_length, max_length)
            if span_ids is None:
                continue
            a, b = span_ids
            marks = {name: max(1, min(10, item[name])) for name in CRITERIA}
            score = round(10 * (0.45 * marks["hook"] + 0.3 * marks["payoff"] + 0.25 * marks["standalone"]))
            found.append(Moment(lines[a].start, lines[b].end, score, item["reason"].strip(), marks, picked_by="model"))
        progress((done + 1) / len(windows))
    return found


def _fit(lines: list[Sentence], a: int, b: int, min_length: float, max_length: float) -> tuple[int, int] | None:
    """Move the ends to whole sentences until the length is allowed. Keep the opening: it was chosen for the hook."""
    if not 0 <= a <= b < len(lines):
        return None
    while b > a and lines[b].end - lines[a].start > max_length:
        b -= 1
    while lines[b].end - lines[a].start < min_length and b + 1 < len(lines):
        if lines[b + 1].end - lines[a].start > max_length:
            break
        b += 1
    while lines[b].end - lines[a].start < min_length and a > 0:
        if lines[b].end - lines[a - 1].start > max_length:
            break
        a -= 1
    if not _finished(lines[b]):  # a pause or the length limit cut the thought: end on a full stop if one is near
        earlier = next((i for i in range(b, a - 1, -1) if _finished(lines[i])), None)
        if earlier is not None and lines[earlier].end - lines[a].start >= min_length:
            b = earlier
        elif b + 1 < len(lines) and _finished(lines[b + 1]) and lines[b + 1].end - lines[a].start <= max_length:
            b += 1
    length = lines[b].end - lines[a].start
    return (a, b) if min_length * 0.8 <= length <= max_length * 1.05 else None


def _finished(line: Sentence) -> bool:
    return bool(SENTENCE_END.search(line.text))


COPY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "hook": {"type": "string"},
        "description": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
    },
    "required": ["title", "hook", "description", "hashtags"],
}

COPY_PROMPT = """This is everything said in a short video:

"{text}"

Write in {language}, the language of the video. Use only what is said in it. Never invent a name, a number or a claim.
- title: under 60 characters, specific, no clickbait, no emoji.
- hook: 3 to 8 words shown on screen in the first seconds, so a viewer wants the answer. Say the most surprising \
thing in the video or ask what it answers, in correct grammar. Do not repeat the first words spoken, which are \
"{opening}". Examples of the tone: "Astronomers shared data 400 years ago", "Why he turned the job down twice".
- description: one or two plain sentences for the post.
- hashtags: 3 to 5, specific to the subject.
"""


def _write(picks: list[Moment], transcript: Transcript, use_llm: bool, notify: Callable[[str], None]) -> list[Moment]:
    for pick in picks:
        words = _skip_run_up(transcript.between(pick.start, pick.end))
        pick.start = words[0].start
        text = join(words)
        if use_llm:
            try:
                copy = llm.ask(
                    COPY_PROMPT.format(
                        text=text, opening=join(words[:8]), language=LANGUAGES.get(transcript.language, "the original language")
                    ),
                    COPY_SCHEMA, temperature=0.4, max_tokens=600,
                )  # fmt: skip
                pick.title = _tidy(copy["title"], 100)
                pick.hook = _tidy(copy["hook"], 70)
                pick.description = copy["description"].strip()
                pick.hashtags = _spoken_tags(copy["hashtags"], text)
                continue
            except llm.LLMUnavailable as error:
                notify(f"{error}. Titles come from the transcript.")
                use_llm = False
        # Without a model, quote the video instead of inventing copy for it. No hook: the first words are the hook.
        opening = sentences(words)[0].text if words else ""
        pick.title = _shorten(opening, 60)
        pick.description = _shorten(text, 200)
    return picks


def _skip_run_up(words: list[Word]) -> list[Word]:
    """Start on the first word that means something: "And so, how did it..." becomes "how did it..."."""
    skip = 0
    while skip < 3 and len(words) - skip > 8 and words[skip].text.strip(" ,.").lower() in RUN_UP:
        skip += 1
    return words[skip:]


def _spoken_tags(tags: list[str], text: str) -> list[str]:
    """Drop hashtags about things nobody mentioned. Small models like to add famous names."""
    said = text.lower()
    kept = []
    for tag in (re.sub(r"[^\w]", "", tag) for tag in tags):
        parts = [p.lower() for p in re.findall(r"[A-Z]?[^\W\dA-Z_]+|[A-Z]+", tag)]
        if any(p in said for p in parts if len(p) > 3 or not p.isascii()) or (tag and tag.lower() in said):
            kept.append(tag)
    return list(dict.fromkeys(kept))[:5]


def _tidy(text: str, limit: int) -> str:
    return _shorten(re.sub(r"\s+", " ", text).strip().strip("\"'“”").rstrip("."), limit)


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


# --- With rules -------------------------------------------------------------------------------------------------------

RUN_UP = {"and", "so", "but", "well", "okay", "ok", "yeah", "um", "uh", "y", "pero", "bueno", "entonces", "eh"}
DANGLING = re.compile(
    r"^(and|but|so|or|because|which|that|this|these|those|it|he|she|they|then|also|well|yeah|yes|no|right|okay|ok|um|uh"
    r"|y|pero|entonces|porque|eso|esto|sí|et|mais|donc|und|aber|also|e|ma|mas)\b",
    re.I,
)
HOUSEKEEPING = re.compile(
    r"\b(subscribe|sponsor|welcome (back )?to|thank(s| you) (so much )?for|next episode|this episode|my guest"
    r"|joining (me|us)|see you next|link in|sign up|before we (start|begin))\b",
    re.I,
)
STRONG = re.compile(
    r"\b(never|nobody|everyone|always|biggest|best|worst|first|only|actually|secret|mistake|wrong|truth|problem"
    r"|imagine|remember|surpris\w+|crazy|love|hate|afraid|died|million|billion|percent|why|how)\b|\d",
    re.I,
)


def _by_rules(lines: list[Sentence], min_length: float, max_length: float, topic: str) -> list[Moment]:
    """Every sentence is tried as an opening. Scores favour strong openings, finished endings and dense speech."""
    wanted = set(re.findall(r"\w{3,}", topic.lower()))
    ideal = min(max_length, max(min_length, 35))
    found = []
    for a, opening in enumerate(lines):
        if HOUSEKEEPING.search(opening.text):
            continue
        best = None
        for b in range(a, len(lines)):
            length = lines[b].end - opening.start
            if length > max_length:
                break
            if length < min_length:
                continue
            pause = lines[b + 1].start - lines[b].end if b + 1 < len(lines) else 2.0
            finished = _finished(lines[b])
            ending = 3 + 3 * finished + min(3, pause * 2) - abs(length - ideal) / ideal * 2
            if best is None or ending > best[0]:
                best = (ending, b)
        if best is None:
            continue
        ending, b = best
        passage = lines[a : b + 1]
        text = " ".join(s.text for s in passage)
        if wanted and not wanted & set(re.findall(r"\w{3,}", text.lower())):
            continue
        length = lines[b].end - opening.start
        hook = 4 + 3 * opening.text.endswith("?") + min(3, len(STRONG.findall(opening.text)))
        hook -= 4 * bool(DANGLING.match(opening.text)) + 2 * (len(opening.text.split()) < 4)
        spoken = sum(s.end - s.start for s in passage) / length
        standalone = 3 + 5 * spoken - 2 * bool(HOUSEKEEPING.search(text)) - 2 * bool(DANGLING.match(opening.text))
        marks = {
            name: max(1, min(10, round(value)))
            for name, value in zip(CRITERIA, (hook, ending, standalone), strict=True)
        }
        score = round(10 * (0.45 * hook + 0.3 * ending + 0.25 * standalone))
        found.append(Moment(opening.start, lines[b].end, max(1, min(100, score)), _explain(opening.text, marks), marks))
    return found


def _explain(opening: str, marks: dict[str, int]) -> str:
    start = (
        "Opens on a question"
        if opening.endswith("?")
        else "Opens on a strong line"
        if marks["hook"] >= 6
        else "Steady passage"
    )
    end = "ends on a finished sentence" if marks["payoff"] >= 6 else "ends mid-conversation"
    return f"{start} and {end}. Chosen by rules, not by a model."


def _best(candidates: list[Moment], count: int) -> list[Moment]:
    """Highest scores first, without two clips that share more than a fifth of the shorter one."""
    chosen: list[Moment] = []
    for moment in sorted(candidates, key=lambda m: -m.score):
        overlap = max(
            (
                (min(moment.end, other.end) - max(moment.start, other.start))
                / min(moment.end - moment.start, other.end - other.start)
                for other in chosen
            ),
            default=0,
        )
        if overlap <= 0.2:
            chosen.append(moment)
        if len(chosen) == count:
            break
    return chosen


LANGUAGES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese",
    "pl": "Polish", "hi": "Hindi", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "ar": "Arabic",
    "ru": "Russian", "tr": "Turkish", "nl": "Dutch", "sv": "Swedish", "id": "Indonesian", "tl": "Filipino",
    "ms": "Malay", "vi": "Vietnamese", "th": "Thai", "uk": "Ukrainian", "el": "Greek", "cs": "Czech",
    "fi": "Finnish", "ro": "Romanian", "da": "Danish", "bg": "Bulgarian", "hr": "Croatian", "sk": "Slovak",
    "ta": "Tamil",
}  # fmt: skip
