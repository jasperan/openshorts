import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from openshorts import moments, studio
from openshorts.media import MediaError, MediaInfo
from openshorts.pipeline import Options
from openshorts.studio import NotFound, Studio

from .conftest import speech


@pytest.fixture
def fake(monkeypatch):
    """The studio with the slow parts replaced: everything except storage, queues and state is instant."""
    made = []

    def make_clip(source, info, transcript, edit, folder, name, *, progress, **_):
        progress(0.5)
        made.append(edit)
        (folder / f"{name}.mp4").write_bytes(b"video")
        (folder / f"{name}.words.json").write_text(
            json.dumps({"language": "en", "words": [[" Hi", 0, 1]], "scenes": []})
        )
        return 5.0

    transcript = studio.Transcript("en", speech("One two three four five six. " * 20))
    monkeypatch.setattr(studio, "make_clip", make_clip)
    monkeypatch.setattr(studio, "transcribe", lambda *_: transcript)
    monkeypatch.setattr(studio.media, "probe", lambda _: MediaInfo(1920, 1080, 30, 60, True, False, True))
    monkeypatch.setattr(
        studio.moments,
        "find",
        lambda *_, **__: [moments.Moment(1, 9, 80, "Good."), moments.Moment(20, 30, 60, "Fine.")],
    )
    return made


def wait(check, seconds=5):
    limit = time.time() + seconds
    while not check():
        assert time.time() < limit, "timed out"
        time.sleep(0.01)


def ready_project(tmp_path):
    s = Studio(tmp_path)
    project_id = s.create(Options(), title="Talk")
    source = s.folder(project_id) / "source.mp4"
    source.write_bytes(b"x")
    s.start(project_id, source)
    wait(lambda: s.get(project_id)["state"] in ("ready", "failed"))
    return s, project_id


def test_a_project_becomes_clips(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    project = s.get(project_id)
    assert project["state"] == "ready", project["error"]
    assert [c["state"] for c in project["clips"]] == ["ready", "ready"]
    assert s.file(project_id, project["clips"][0]["urls"]["video"].split("/", 3)[3]).read_bytes() == b"video"
    assert s.list()[0]["clips"] == 2


def test_an_edit_makes_a_new_file_and_drops_the_old_one(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    clip = s.get(project_id)["clips"][0]
    s.edit_clip(project_id, clip["id"], {"style": "beat", "cuts": [[2, 3]]})
    wait(lambda: s.get(project_id)["clips"][0]["revision"] == 2)
    assert fake[-1].style == "beat"
    assert fake[-1].cuts == [(2, 3)]
    folder = tmp_path / project_id / "clips" / clip["id"]
    wait(lambda: [p.name for p in folder.glob("*.mp4")] == ["2.mp4"])


def test_text_for_the_post_does_not_render_again(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    count = len(fake)
    s.edit_clip(project_id, s.get(project_id)["clips"][0]["id"], {"title": "New"})
    assert s.get(project_id)["clips"][0]["state"] == "ready"
    assert len(fake) == count


@pytest.mark.parametrize(
    "changes",
    [
        {"start": 9}, {"end": 1000}, {"start": -1}, {"style": "../x"}, {"layout": "diagonal"}, {"cuts": [[3, 2]]},
        {"dub": {"language": "xx", "voice": "female"}}, {"revision": 9}, {"id": "x"},
    ],
)  # fmt: skip
def test_impossible_edits_are_refused_and_change_nothing(fake, tmp_path, changes):
    s, project_id = ready_project(tmp_path)
    before = s.get(project_id)
    with pytest.raises(ValueError):
        s.edit_clip(project_id, before["clips"][0]["id"], changes)
    assert s.get(project_id) == before


def test_only_the_last_of_several_quick_edits_is_kept(fake, tmp_path, monkeypatch):
    s, project_id = ready_project(tmp_path)
    gate, quick = threading.Event(), studio.make_clip

    def slow(*args, progress, **kwargs):
        gate.wait(5)
        return quick(*args, progress=progress, **kwargs)

    monkeypatch.setattr(studio, "make_clip", slow)
    clip_id = s.get(project_id)["clips"][0]["id"]
    for style in ("beat", "clean", "serif"):
        s.edit_clip(project_id, clip_id, {"style": style})
    gate.set()
    wait(lambda: s.get(project_id)["clips"][0]["state"] == "ready")
    assert s.get(project_id)["clips"][0]["revision"] == 2
    assert fake[-1].style == "serif"


def test_projects_survive_a_restart_and_interrupted_work_can_be_retried(fake, tmp_path):
    _s, project_id = ready_project(tmp_path)
    path = tmp_path / project_id / "project.json"
    data = json.loads(path.read_text())
    data["state"] = "working"
    data["clips"][1].update(state="rendering", revision=0)
    path.write_text(json.dumps(data))

    again = Studio(tmp_path)
    assert again.get(project_id)["state"] == "failed"
    again.retry(project_id)
    wait(lambda: again.get(project_id)["state"] == "ready")
    assert [c["state"] for c in again.get(project_id)["clips"]] == ["ready", "ready"]


def test_a_known_problem_is_explained_and_a_bug_is_not_leaked(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(studio.media, "probe", lambda _: (_ for _ in ()).throw(MediaError("no video track")))
    s, project_id = ready_project(tmp_path)
    assert s.get(project_id)["error"] == "no video track"
    monkeypatch.setattr(studio.media, "probe", lambda _: (_ for _ in ()).throw(KeyError("/secret/path")))
    s.retry(project_id)
    wait(lambda: s.get(project_id)["state"] == "failed" and "log" in (s.get(project_id)["error"] or ""))
    assert "secret" not in s.get(project_id)["error"]


def test_files_outside_the_project_cannot_be_read(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    (tmp_path / "secret.mp4").write_bytes(b"secret")
    for name in (
        "../secret.mp4",
        "/etc/passwd",
        "project.json",
        "clips/../../secret.mp4",
        str(tmp_path / "secret.mp4"),
    ):
        with pytest.raises(NotFound):
            s.file(project_id, name)


def test_deleting_removes_the_folder(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    s.delete(project_id)
    assert not Path(tmp_path, project_id).exists()
    with pytest.raises(NotFound):
        s.get(project_id)


def test_correcting_a_word_renders_the_clip_that_says_it(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    index = next(i for i, w in enumerate(s.transcript(project_id).words) if w.start > 2)
    s.fix_words(project_id, {index: "Kounaves"})
    assert s.transcript(project_id).words[index].text == " Kounaves"
    wait(lambda: s.get(project_id)["clips"][0]["revision"] == 2)
    assert s.get(project_id)["clips"][1]["revision"] == 1


def test_editing_a_clip_while_the_video_is_processed_does_not_stop_the_rest(fake, tmp_path, monkeypatch):
    begun, edited = threading.Event(), threading.Event()
    make = studio.make_clip

    def slow(*args, progress, **kwargs):
        if not begun.is_set():
            begun.set()
            edited.wait(5)
        progress(0.5)
        return make(*args, progress=progress, **kwargs)

    monkeypatch.setattr(studio, "make_clip", slow)
    s = Studio(tmp_path)
    project_id = s.create(Options(), title="Talk")
    (s.folder(project_id) / "source.mp4").write_bytes(b"")
    s.start(project_id, s.folder(project_id) / "source.mp4")
    begun.wait(5)
    s.edit_clip(project_id, s.get(project_id)["clips"][0]["id"], {"style": "beat"})
    edited.set()
    wait(lambda: s.get(project_id)["state"] == "ready")
    wait(lambda: all(c["state"] == "ready" for c in s.get(project_id)["clips"]))


def test_an_edit_is_taken_up_again_after_a_restart(fake, tmp_path):
    _s, project_id = ready_project(tmp_path)
    path = tmp_path / project_id / "project.json"
    data = json.loads(path.read_text())
    data["clips"][0].update(state="queued", style="beat")
    path.write_text(json.dumps(data))

    again = Studio(tmp_path)
    wait(lambda: again.get(project_id)["clips"][0]["revision"] == 2)


def test_corrections_made_at_the_same_time_are_all_kept(fake, tmp_path):
    s, project_id = ready_project(tmp_path)
    count = len(s.transcript(project_id).words)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: s.fix_words(project_id, {i: f"fixed{i}"}), range(count)))
    assert [w.text.strip() for w in s.transcript(project_id).words] == [f"fixed{i}" for i in range(count)]


def test_stopping_marks_the_clips_that_were_not_made(fake, tmp_path, monkeypatch):
    def slow(*args, progress, **kwargs):
        for _ in range(500):
            progress(0.1)
            time.sleep(0.01)
        return 5.0

    monkeypatch.setattr(studio, "make_clip", slow)
    s = Studio(tmp_path)
    project_id = s.create(Options(), title="Talk")
    (s.folder(project_id) / "source.mp4").write_bytes(b"")
    s.start(project_id, s.folder(project_id) / "source.mp4")
    wait(lambda: any(c["state"] == "rendering" for c in s.get(project_id)["clips"]))
    s.cancel(project_id)
    assert {c["state"] for c in s.get(project_id)["clips"]} == {"failed"}


def test_a_clip_the_user_adds_gets_a_title_and_a_post(fake, tmp_path, monkeypatch):
    def write(picks, *_):
        picks[0].title, picks[0].hook, picks[0].description = "Bridges sing", "Why bridges sing", "About wind."

    monkeypatch.setattr(studio.llm, "require", lambda: None)
    monkeypatch.setattr(studio.moments, "write", write)
    s, project_id = ready_project(tmp_path)
    clip_id = s.add_clip(project_id, 0, 4)
    wait(lambda: s.get(project_id)["clips"][-1]["state"] == "ready")
    clip = s.get(project_id)["clips"][-1]
    assert (clip["id"], clip["title"], clip["hook"]) == (clip_id, "Bridges sing", "Why bridges sing")
