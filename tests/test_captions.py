import itertools

import numpy as np
import pytest

from openshorts import captions
from openshorts.captions import STYLES
from openshorts.transcript import Word

from .conftest import speech


@pytest.mark.parametrize("style", STYLES.values(), ids=STYLES)
def test_pages_keep_every_word_in_order_within_the_limits(style):
    words = speech(
        "The quick brown fox jumps over the lazy dog, then it sleeps. Nobody knows why it does that at noon!"
    )
    result = captions.pages(words, style)
    assert [w for page in result for w in page.words] == words
    for page in result:
        assert len(page.words) <= style.max_words
        assert len(page.words) == 1 or sum(len(w.text) for w in page.words) <= style.max_chars + 1
    assert all(a.end <= b.start + 1e-6 for a, b in itertools.pairwise(result))


def test_a_sentence_end_always_ends_the_caption():
    result = captions.pages(speech("Stop. Go on now."), STYLES["clean"])
    assert result[0].words[-1].text.strip() == "Stop."


@pytest.mark.parametrize("style", STYLES.values(), ids=STYLES)
def test_text_stays_inside_the_picture(style):
    image = captions.draw_page(["Donaudampfschifffahrtsgesellschaft", "incomprehensibilities"], 0, style)
    alpha = np.asarray(image)[..., 3]
    columns = np.flatnonzero(alpha.max(axis=0) > 60)
    assert columns[0] > 40
    assert columns[-1] < captions.WIDTH - 40


def test_only_the_spoken_word_is_marked():
    style = STYLES["marker"]
    red = np.array(captions._rgb(style.box))

    def middle_of_red(spoken):
        pixels = np.asarray(captions.draw_page(["left", "right"], spoken, style))[..., :3].astype(int)
        return np.flatnonzero((np.abs(pixels - red).sum(axis=2) < 12).any(axis=0)).mean()

    assert middle_of_red(0) < captions.WIDTH / 2 < middle_of_red(1)


def test_drawing_changes_the_frame_only_while_someone_speaks():
    captioner = captions.Captioner([Word(" Hello", 1.0, 1.5)], STYLES["marker"])
    for time, drawn in ((0.5, False), (1.2, True), (5.0, False)):
        frame = np.zeros((1920, 1080, 3), np.uint8)
        captioner.draw(frame, time, 1344)
        assert frame.any() == drawn


def test_srt_has_valid_times_and_text():
    text = captions.srt([Word(" Hi", 59.9995, 60.2), Word(" there.", 60.2, 61)])
    assert text.startswith("1\n00:01:00,000 --> 00:01:0")
    assert "Hi there." in text


@pytest.mark.parametrize(
    "language, text", [("ru", "Почему мосты поют"), ("el", "Γιατί οι γέφυρες"), ("vi", "Tại sao cầu")]
)
@pytest.mark.parametrize("style", captions.STYLES.values(), ids=captions.STYLES)
def test_bundled_fonts_have_the_letters(style, language, text):
    font = captions._font(style.font, style.weight, 60, language)
    missing = bytes(font.getmask("\uffff"))
    assert all(bytes(font.getmask(letter)) != missing for letter in text if letter != " ")


def test_right_to_left_captions_start_on_the_right():
    # The spoken word sits in a coloured box, so its place shows in the red channel.
    def center(language):
        red = np.asarray(
            captions.draw_page([" אחת", " שתיים", " שלוש"], 0, captions.STYLES["marker"], language)
        ).astype(int)
        return np.nonzero((red[..., 0] - red[..., 1] > 120).any(axis=0))[0].mean()

    assert center("he") > captions.WIDTH / 2 > center("en")
