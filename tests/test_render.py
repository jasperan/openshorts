import numpy as np
import pytest

from openshorts import media, reframe, render
from openshorts.render import Edit, _Timeline, ranges
from openshorts.transcript import Transcript, Word

from .conftest import speech


def test_long_pauses_are_cut_and_short_ones_kept():
    words = [Word(" a", 1, 1.3), Word(" b", 1.7, 2), Word(" c", 5, 5.4)]
    kept = ranges(Edit(1, 5.4), words, 10)
    assert len(kept) == 2
    assert kept[0][1] == pytest.approx(2.22)
    assert kept[1][0] == pytest.approx(4.88)
    assert len(ranges(Edit(1, 5.4, keep_pauses=True), words, 10)) == 1


def test_overlapping_cuts_and_cuts_past_the_edges():
    words = speech("one two three four five six seven eight nine ten")
    edit = Edit(0, words[-1].end, keep_pauses=True, cuts=[(0.9, 1.5), (1.2, 1.8), (-5, 0.3), (2.7, 99)])
    kept = ranges(edit, words, 20)
    assert [(round(a, 2), round(b, 2)) for a, b in kept] == [(0.3, 0.9), (1.8, 2.7)]


def test_cutting_everything_leaves_nothing():
    words = speech("one two three")
    assert ranges(Edit(0, 0.9, cuts=[(-1, 5)]), words, 5) == []


def test_the_clip_does_not_run_into_the_next_word():
    words = [Word(" last.", 1, 2), Word(" next", 2.1, 2.5)]
    assert ranges(Edit(1, 2), words, 10)[-1][1] < 2.1


def test_words_move_to_the_clock_of_the_clip():
    timeline = _Timeline.build([(10, 11), (15, 16)], 30)
    words = timeline.words([Word(" a", 10.5, 10.8), Word(" gone", 12, 13), Word(" b", 15.2, 15.5)])
    assert [(w.text, round(w.start, 2)) for w in words] == [(" a", 0.5), (" b", 1.2)]
    assert timeline.duration == pytest.approx(2)


@pytest.mark.parametrize(("fps", "want"), [(59.94, 29.97), (60, 30), (30, 30), (25, 25), (23.976, 23.976), (120, 30)])
def test_output_rate(fps, want):
    info = media.MediaInfo(1920, 1080, fps, 10, True, False, True)
    assert render.output_fps(info) == pytest.approx(want)


def loud_at(path, duration):
    samples = np.abs(media.audio(path, 0, duration, 48_000, 1)[:, 0])
    return np.flatnonzero(samples > samples.max() * 0.4)[0] / 48_000


def bright_at(path, info):
    for i, frame in enumerate(media.frames(path, info, 0, info.duration, info.fps, 108, 192)):
        if frame[96].mean() > 200:
            return i / info.fps
    raise AssertionError("no flash")


@pytest.mark.parametrize("cuts", [[], [(1.0, 2.0)]])
def test_picture_and_sound_stay_together(video, tmp_path, cuts):
    info = media.probe(video)
    words = [Word(" one", 0.5, 0.9), Word(" two", 2.2, 2.6), Word(" three.", 5.0, 5.4)]
    edit = Edit(0.5, 5.4, layout="fit", style="none", keep_pauses=True, cuts=cuts)
    kept = ranges(edit, words, info.duration)
    analysis = reframe.analyse(video, info, kept[0][0], kept[-1][1] - kept[0][0])
    out = tmp_path / "clip.mp4"
    length = render.render(
        video, info, Transcript("en", words), edit, analysis, out,
        preview=tmp_path / "small.mp4", poster=tmp_path / "poster.jpg",
    )  # fmt: skip
    made = media.probe(out)
    assert (made.width, made.height) == (1080, 1920)
    assert made.duration == pytest.approx(length, abs=0.05)
    assert length == pytest.approx(sum(b - a for a, b in kept), abs=0.1)
    assert bright_at(out, made) == pytest.approx(loud_at(out, length), abs=0.045)
    assert media.probe(tmp_path / "small.mp4").height == 960
    assert (tmp_path / "poster.jpg").stat().st_size > 1000


def test_a_failed_render_leaves_no_file(video, tmp_path, monkeypatch):
    info = media.probe(video)
    words = [Word(" one", 0.5, 0.9), Word(" two.", 2.2, 2.6)]
    edit = Edit(0.5, 2.6)
    analysis = reframe.analyse(video, info, 0, 3)

    def broken(*_):
        raise RuntimeError("boom")

    monkeypatch.setattr(render._Painter, "paint", broken)
    with pytest.raises(RuntimeError):
        render.render(video, info, Transcript("en", words), edit, analysis, tmp_path / "clip.mp4")
    assert not list(tmp_path.glob("*.mp4"))


@pytest.mark.parametrize("off", [-1.6, -0.4, 0.7, 1.9])
def test_the_framing_changes_on_the_very_frame_of_the_cut(off):
    # Shots are found at 25 frames per second and drawn at 29.97, so the expected frame is rarely the real one.
    frames = [np.full((36, 64, 3), 20 if i < 40 else 200, np.uint8) for i in range(80)]
    shots = [shot for _, shot in render._with_shots(frames, [0, 40 + off])]
    assert shots == [0] * 40 + [1] * 40


def test_shots_before_the_clip_are_skipped():
    frames = [np.full((36, 64, 3), 90, np.uint8)] * 20
    assert {shot for _, shot in render._with_shots(frames, [-200, -90, 500])} == {1}
