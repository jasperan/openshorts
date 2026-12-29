import json

import numpy as np
import pytest

from openshorts.media import MediaInfo
from openshorts.reframe import (
    FPS,
    Analysis,
    Shot,
    Track,
    _bars,
    _conversation,
    _floor,
    _path,
    _shots,
    _speakers,
    heads,
    plan,
)

WIDE = MediaInfo(1920, 1080, 30, 60, True, False, True)
SECONDS = 12
LENGTH = SECONDS * FPS


def person(x, height=0.2, talking=None, y=0.3):
    boxes = np.tile([x, y, height * 9 / 16 * 0.8, height], (LENGTH, 1)).astype(float)
    return Track(boxes, 1.0, talking)


def talk(*spans):
    score = np.full(LENGTH, -2.0)
    for a, b in spans:
        score[int(a * FPS) : int(b * FPS)] = 2.0
    return score


def layout(*tracks, mode="auto", info=WIDE, area=(0, 0, 1, 1)):
    return plan(Analysis(0, LENGTH, area, [Shot(0, LENGTH, list(tracks))]), info, mode)


def test_one_person_is_centred_and_inside_the_picture():
    for x in (0.02, 0.5, 0.97):
        (scene,) = layout(person(x))
        left, top, w, h = scene.panes[0].source[0]
        assert scene.kind == "speaker"
        assert left >= 0
        assert left + w <= 1 + 1e-9
        assert top >= 0
        assert top + h <= 1 + 1e-9
        assert w * 1920 / (h * 1080) == pytest.approx(9 / 16, abs=0.01)
    middle = layout(person(0.5))[0].panes[0].source[0]
    assert middle[0] + middle[2] / 2 == pytest.approx(0.5, abs=0.01)


def test_two_people_who_both_talk_are_stacked_without_showing_the_other_one():
    (scene,) = layout(person(0.25, talking=talk((0, 6))), person(0.75, talking=talk((6, 12))))
    assert scene.kind == "split"
    top, bottom = (pane.source[0] for pane in scene.panes)
    assert top[0] + top[2] <= 0.5 + 1e-9
    assert bottom[0] >= 0.5 - 1e-9


def test_when_one_person_talks_the_other_is_not_shown():
    scenes = layout(person(0.25, talking=talk((0, 12))), person(0.75, talking=talk()))
    assert [s.kind for s in scenes] == ["speaker"]
    x, _, w, _ = scenes[0].panes[0].source[0]
    assert x < 0.25 < x + w


def test_speaker_layout_cuts_to_whoever_talks():
    scenes = layout(person(0.25, talking=talk((0, 6))), person(0.75, talking=talk((6, 12))), mode="speaker")
    assert len(scenes) == 2
    assert scenes[1].first == pytest.approx(6 * FPS, abs=FPS * 0.5)


def test_a_short_interjection_does_not_cut_the_camera():
    shot = Shot(0, LENGTH, [person(0.25, talking=talk((0, 5), (5.6, 12))), person(0.75, talking=talk((5, 5.6)))])
    assert set(_speakers(shot)) == {0}


def test_people_close_together_share_the_crop():
    scenes = layout(person(0.45, talking=talk((0, 6))), person(0.55, talking=talk((6, 12))))
    assert all(s.kind == "speaker" for s in scenes)


def test_no_face_a_webcam_in_the_corner_and_vertical_video_show_everything():
    assert layout()[0].kind == "fit"
    assert layout(person(0.9, height=0.12, y=0.85))[0].kind == "fit"
    phone = MediaInfo(1080, 1920, 30, 60, True, False, True)
    assert layout(person(0.5), info=phone)[0].kind == "fit"


def test_black_bars_are_never_shown():
    (scene,) = layout(person(0.5), area=(0, 0.1, 1, 0.9))
    _, top, _, height = scene.panes[0].source[0]
    assert top >= 0.1 - 1e-9
    assert top + height <= 0.9 + 1e-9


def test_bars_are_found_and_dark_pictures_are_not_mistaken_for_them():
    peaks = np.full(1000, 180.0)
    peaks[:100] = peaks[-100:] = 4
    assert _bars(peaks) == pytest.approx((0.103, 0.897))
    assert _bars(np.full(1000, 10.0)) == (0.0, 1.0)


def test_camera_holds_still_for_small_moves_and_glides_for_large_ones():
    wobble = 0.5 + 0.02 * np.sin(np.linspace(0, 30, 300))
    assert np.ptp(_path(wobble, 0.3)) == 0
    walk = np.concatenate([np.full(100, 0.2), np.linspace(0.2, 0.8, 100), np.full(100, 0.8)])
    path = _path(walk, 0.3)
    assert abs(path[-1] - 0.8) < 0.3 * 0.2
    assert np.abs(np.diff(path)).max() < 0.012


def test_cuts_are_found_but_fast_motion_is_not_a_cut():
    changes = [2.0] * 100
    changes[40] = 60.0
    assert _shots(changes) == [(0, 40), (40, 100)]
    assert _shots([25.0] * 100) == [(0, 100)]


def test_analysis_survives_json():
    track = person(0.4, talking=talk((0, 2)))
    track.window = (0.1, 0.1, 0.5, 0.9)
    before = Analysis(3.5, LENGTH, (0, 0.1, 1, 0.9), [Shot(0, LENGTH, [track])])
    after = Analysis.from_dict(json.loads(json.dumps(before.to_dict())))
    assert after.shots[0].tracks[0].window == track.window
    np.testing.assert_allclose(after.shots[0].tracks[0].talking, track.talking)


def test_the_split_ends_when_only_one_person_goes_on_talking():
    order = np.array([0] * 8 * FPS + [1] * 40 * FPS)
    together = _conversation(order)
    assert together[: 10 * FPS].all()
    assert not together[15 * FPS :].any()
    assert not _conversation(np.zeros(500, int)).any()
    assert _conversation(np.array(([0] * 3 * FPS + [1] * 3 * FPS) * 6)).all()


def test_heads_are_placed_where_the_viewer_sees_them():
    track = person(0.5, height=0.2, y=0.4)
    analysis = Analysis(0, LENGTH, (0, 0, 1, 1), [Shot(0, LENGTH, [track])])
    (scene,) = plan(analysis, WIDE)
    ((left, top, right, bottom),) = heads(analysis, scene, 10, WIDE)
    assert (left + right) / 2 == pytest.approx(540, abs=2)
    assert 0 < top < bottom < 1920


def test_a_name_bar_is_found_and_cropped_away():
    rng = np.random.default_rng(3)
    wall = rng.integers(40, 90, (90, 160), np.uint8)
    bar = wall.copy()
    bar[70:82, 12:140] = 230
    assert _floor([wall] * 10 + [bar] * 20) == pytest.approx(70 / 90)
    moving = [np.roll(wall, i, axis=1) for i in range(30)]
    assert _floor(moving) == _floor([wall] * 30) == _floor([wall, bar]) == 1.0

    shot = Shot(0, LENGTH, [person(0.5)], floor=0.78)
    (scene,) = plan(Analysis(0, LENGTH, (0, 0, 1, 1), [shot]), WIDE)
    _, top, _, height = scene.panes[0].source[0]
    assert top + height <= 0.78
