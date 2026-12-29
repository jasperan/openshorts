import numpy as np
import pytest

from openshorts import dub, llm
from openshorts.media import SAMPLE_RATE
from openshorts.transcript import Sentence, Word


def tone(seconds):
    return np.full((round(seconds * SAMPLE_RATE), 2), 0.5, np.float32)


def test_sentences_start_with_the_original_when_they_fit():
    lines = [Sentence("a", 0.5, 2, 0, 0), Sentence("b", 5, 7, 1, 1)]
    track, words = dub._lay_out(lines, [(tone(1), [Word(" uno", 0, 1)]), (tone(1), [Word(" dos", 0.2, 1)])], 8)
    assert len(track) == 8 * SAMPLE_RATE
    assert [w.start for w in words] == pytest.approx([0.5, 5.2])
    assert not track[: int(0.45 * SAMPLE_RATE)].any()
    assert track[int(5.5 * SAMPLE_RATE)].any()


def test_long_translations_are_sped_up_and_never_overlap():
    lines = [Sentence("a", 0, 2, 0, 0), Sentence("b", 2, 4, 1, 1)]
    spoken = [(tone(2.4), [Word(" uno", 0, 2.4)]), (tone(2.4), [Word(" dos", 0, 2.4)])]
    _, words = dub._lay_out(lines, spoken, 4.4)
    assert words[1].start >= words[0].end
    assert words[1].end <= 4.4 + 0.1


def test_punctuation_returns_to_the_words():
    marks = [Word(" Hola", 0, 1), Word(" qué", 1, 2), Word(" tal", 2, 3)]
    assert next(w.text for w in dub._restore_punctuation(marks, "Hola, ¿qué tal?")) == " Hola,"
    assert marks[-1].text == " tal?"


def test_a_partial_translation_is_an_error(monkeypatch):
    monkeypatch.setattr(llm, "ask", lambda *_, **__: {"lines": ["uno"]})
    with pytest.raises(llm.LLMUnavailable):
        dub._translate([Sentence("a", 0, 1, 0, 0), Sentence("b", 1, 2, 1, 1)], "es")


def test_french_keeps_the_question_mark_after_a_space():
    marks = [Word("Où", 0, 1), Word("êtes-vous", 1, 2), Word("Ici", 2, 3)]
    assert [w.text for w in dub._restore_punctuation(marks, "Où êtes-vous ? Ici.")] == [" Où", " êtes-vous ?", " Ici."]
