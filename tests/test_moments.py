import pytest

from openshorts import llm, moments
from openshorts.transcript import Transcript, Word, sentences

from .conftest import speech

TALK = (
    "Welcome to the show and thank you for joining us today. "
    "Why do bridges sing in the wind? The cables are strings and the wind is the bow. "
    "Every bridge has its own note and engineers can hear when something is wrong. "
    "So that is one part. "
    "In 1940 a bridge in Tacoma sang so loudly that it tore itself apart in front of a camera. "
    "Nobody died except a dog called Tubby. Every engineer has watched that film since then."
)


@pytest.fixture
def talk() -> Transcript:
    return Transcript("en", speech(TALK, pace=0.35))


def answers(monkeypatch, *picks, copy=None):
    monkeypatch.setattr(llm, "require", lambda: None)
    prompts = []

    def ask(prompt, schema, **_):
        prompts.append(prompt)
        if "moments" in schema["properties"]:
            return {"moments": list(picks)}
        return copy or {
            "title": "Singing bridges",
            "hook": "Bridges can sing",
            "description": "Wind.",
            "hashtags": ["#bridge s"],
        }

    monkeypatch.setattr(llm, "ask", ask)
    return prompts


def pick(first, last, hook=8, payoff=8, standalone=8):
    return {
        "first": first,
        "last": last,
        "reason": "It sings.",
        "hook": hook,
        "payoff": payoff,
        "standalone": standalone,
    }


def test_clips_start_and_end_on_sentences(monkeypatch, talk):
    answers(monkeypatch, pick(1, 3))
    found = moments.find(talk, 60, min_length=5, max_length=30)
    lines = sentences(talk.words)
    assert (found[0].start, found[0].end) == (lines[1].start, lines[3].end)
    assert found[0].picked_by == "model"
    assert found[0].hashtags == ["bridges"]


def test_a_pick_that_is_too_long_ends_on_an_earlier_full_stop(monkeypatch, talk):
    answers(monkeypatch, pick(1, 7))
    found = moments.find(talk, 60, min_length=5, max_length=12)
    assert found[0].end - found[0].start <= 12
    assert found[0].end in [line.end for line in sentences(talk.words)]


def test_sentence_numbers_outside_the_transcript_do_not_crash(monkeypatch, talk):
    answers(monkeypatch, pick(400, 900), pick(-3, 2))
    assert all(m.end <= talk.words[-1].end for m in moments.find(talk, 60, min_length=5, max_length=30))


def test_overlapping_picks_keep_the_better_one(monkeypatch, talk):
    answers(monkeypatch, pick(1, 3, hook=4), pick(2, 3, hook=9))
    found = moments.find(talk, 60, min_length=4, max_length=30, count=5)
    assert len(found) == 1
    assert found[0].criteria["hook"] == 9


def test_the_whole_transcript_is_read(monkeypatch):
    lines = " ".join(f"Sentence number {i} says something about bridges today." for i in range(900))
    long = Transcript("en", speech(lines))
    prompts = answers(monkeypatch)
    moments.find(long, long.words[-1].end)
    everything = "\n".join(prompts)
    assert all(f"number {i} says" in everything for i in range(900))
    assert max(map(len, prompts)) < moments.WINDOW_CHARS + 3000


def test_without_ollama_rules_pick_and_say_so(monkeypatch, talk):
    def gone():
        raise llm.LLMUnavailable("Ollama is not running at http://x")

    monkeypatch.setattr(llm, "require", gone)
    notes = []
    found = moments.find(talk, 60, min_length=5, max_length=15, count=1, notify=notes.append)
    assert "Ollama is not running" in notes[0]
    assert found[0].picked_by == "rules"
    opening = moments.join(talk.between(found[0].start, found[0].end))
    assert opening.startswith(("Why do bridges sing", "In 1940"))  # not the welcome, not "So that is one part"


def test_topic_limits_the_rules(talk):
    found = moments.find(talk, 60, min_length=5, max_length=15, topic="Tubby the dog", use_llm=False)
    assert found
    assert all("Tubby" in moments.join(talk.between(m.start, m.end)) for m in found)


def test_run_up_words_are_skipped(monkeypatch):
    words = speech("And so, how did the bridge fall down in the end after all? It sang itself to pieces that very day.")
    answers(monkeypatch, pick(0, 1))
    found = moments.find(Transcript("en", words), 100, min_length=3, max_length=5)
    assert found == [] or words[2].start == found[0].start


def test_no_speech_gives_no_moments():
    assert moments.find(Transcript("en", []), 100, use_llm=False) == []


def test_abbreviations_do_not_end_a_sentence():
    assert len(sentences(speech("Dr. Smith met Mr. Jones. They talked."))) == 2


def test_pauses_end_a_sentence():
    words = [Word(" one", 0, 0.3), Word(" two", 0.4, 0.7), Word(" three", 3.0, 3.3)]
    assert [s.text for s in sentences(words)] == ["one two", "three"]


def test_hashtags_about_things_nobody_said_are_dropped():
    text = "We leave low Earth orbit with Artemis, and I am nervous."
    assert moments._spoken_tags(["#SpaceX", "#LowEarthOrbit", "Artemis", "#AstronautLife"], text) == [
        "LowEarthOrbit",
        "Artemis",
    ]


def test_a_very_short_recording_is_one_clip():
    transcript = Transcript("en", speech("Only one short thing is said here."))
    [moment] = moments.find(transcript, 5, use_llm=False)
    assert moment.end - moment.start < 15
