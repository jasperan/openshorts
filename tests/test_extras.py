"""AI Shorts, YouTube Studio and publishing, without the network: providers are played by httpx.MockTransport."""

import io
import json
import logging
import socket
import subprocess
import sys
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from PIL import Image

from openshorts import llm
from openshorts.extras import common, publish, storage, thumbnails, ugc, ugc_script, ugc_video
from openshorts.media import MediaError
from openshorts.transcript import Sentence, Transcript, Word

PUBLIC = "93.184.215.14"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for name in ("GEMINI_API_KEY", "FAL_KEY", "ELEVENLABS_API_KEY", "AWS_S3_BUCKET", "AWS_S3_PUBLIC_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(storage, "_cache", None)
    for module in (ugc, thumbnails):
        monkeypatch.setattr(module, "settings", replace(module.settings, home=tmp_path / "home"))
    thumbnails._sessions.clear()
    thumbnails._uploads.clear()
    return tmp_path / "home"


@pytest.fixture
def api():
    app = FastAPI()
    for router in (publish.router, ugc.router, thumbnails.router):
        app.include_router(router)
    for error, status in ((MediaError, 400), (llm.LLMUnavailable, 503)):
        app.add_exception_handler(error, lambda _, e, status=status: JSONResponse({"detail": str(e)}, status))
    with TestClient(app) as client:
        yield client


@pytest.fixture
def web(monkeypatch):
    """Serve `web.pages[(method, host, path)]` and record requests. Hosts resolve as `web.names` says."""
    state = SimpleNamespace(pages={}, names={}, requests=[])

    def handle(request: httpx.Request) -> httpx.Response:
        request.read()
        state.requests.append(request)
        page = state.pages.get((request.method, request.headers["host"], request.url.path), httpx.Response(404))
        return page(request) if callable(page) else page

    def resolve(host, port, *_, **__):
        address = state.names.get(host, host if host[0].isdigit() or ":" in host else PUBLIC)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    make = lambda timeout=60: httpx.Client(transport=httpx.MockTransport(handle), timeout=timeout)  # noqa: E731
    for module in (common, publish, ugc_video):
        monkeypatch.setattr(module, "client", make)
    return state


def picture(size=(300, 400), kind="PNG", **options) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "#446688").save(out, kind, **options)
    return out.getvalue()


SCRIPT = {
    "title": "Invoices",
    "hook_text": "Stop typing invoices",
    "segments": [
        {"type": "hook", "narration": "Still typing invoices by hand?"},
        {"type": "problem", "narration": "It takes hours every week.", "broll_prompt": "A desk full of paper"},
        {"type": "solution", "narration": "Acme reads them for you."},
        {"type": "demo", "narration": "Drop a file and it is done.", "broll_prompt": "A tidy desk"},
        {"type": "cta", "narration": "The link is in the bio."},
    ],
    "caption": "Invoices without typing",
    "hashtags": ["#invoices"],
}


# --- Fetching from the web --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/", "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/", "http://0.0.0.0/", "http://224.0.0.1/", "http://[::1]/", "http://[fd00::1]/",
        "http://[::ffff:127.0.0.1]/", "http://[64:ff9b::7f00:1]/", "http://[2002:7f00:1::]/",
        "file:///etc/passwd", "ftp://example.com/", "http://user:pw@example.com/", "nonsense",
    ],
)  # fmt: skip
def test_only_public_addresses_are_fetched(web, url):
    with pytest.raises(MediaError):
        common.fetch(url, 1000)
    assert not web.requests


def test_a_name_that_points_inside_is_refused(web):
    web.names["intranet.example"] = "192.168.0.10"
    with pytest.raises(MediaError, match="public internet"):
        common.fetch("https://intranet.example/", 1000)
    assert not web.requests


@pytest.mark.parametrize("target", ["http://127.0.0.1:8000/admin", "//inside.example/", "file:///etc/passwd"])
def test_every_redirect_is_checked(web, target):
    web.names["inside.example"] = "10.0.0.1"
    web.pages["GET", "example.com", "/"] = httpx.Response(302, headers={"location": target})
    with pytest.raises(MediaError):
        common.fetch("https://example.com/", 1000)
    assert len(web.requests) == 1


def test_the_connection_goes_to_the_checked_address(web):
    web.pages["GET", "example.com", "/a"] = httpx.Response(302, headers={"location": "/b"})
    web.pages["GET", "example.com", "/b"] = httpx.Response(200, content=b"hello")
    body, _, final = common.fetch("https://example.com/a", 1000)
    assert (body, final) == (b"hello", "https://example.com/b")
    for request in web.requests:
        assert request.url.host == PUBLIC
        assert request.extensions["sni_hostname"] == "example.com"


def test_large_answers_and_redirect_loops_stop(web, tmp_path):
    web.pages["GET", "example.com", "/big"] = httpx.Response(200, content=b"x" * 2000)
    web.pages["GET", "example.com", "/loop"] = httpx.Response(302, headers={"location": "/loop"})
    with pytest.raises(MediaError, match="larger"):
        common.fetch("https://example.com/big", 1000)
    with pytest.raises(MediaError, match="larger"):
        common.download("https://example.com/big", tmp_path / "file", limit=1000)
    assert not list(tmp_path.glob("*file*"))
    with pytest.raises(MediaError, match="too many times"):
        common.fetch("https://example.com/loop", 1000)


def test_scraping_stays_on_the_host_and_skips_a_bad_page(web):
    html = '<title>Acme</title><p>Invoices</p><a href="/pricing">x</a><a href="https://other.example/about">y</a>'
    html += '<a href="/features">z</a>'
    kind = {"content-type": "text/html"}
    web.pages["GET", "acme.example", "/"] = httpx.Response(200, html=html)
    web.pages["GET", "acme.example", "/pricing"] = httpx.Response(200, content=b"<p>Ten dollars</p>", headers=kind)
    web.pages["GET", "acme.example", "/features"] = httpx.Response(302, headers={"location": "http://127.0.0.1/"})
    text = ugc_script.scrape("https://acme.example/")
    assert "Invoices" in text and "Ten dollars" in text
    assert {r.headers["host"] for r in web.requests} == {"acme.example"}


# --- Files and images -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "/videos/actors/../../secret.jpg", "/videos/../../../etc/passwd", "/etc/passwd", "http://127.0.0.1/x.png",
        "https://example.com/actor.png", "/videos/actors/" + "a" * 32 + ".jpg",
    ],
)  # fmt: skip
def test_a_selected_actor_must_be_one_the_server_made(api, web, home, url):
    home.mkdir(parents=True)
    (home / "secret.jpg").write_bytes(picture(kind="JPEG"))
    body = {"script": SCRIPT, "voice_id": "abcdefgh1234", "selected_actor_url": url}
    answer = api.post("/api/saasshorts/generate", json=body, headers={"X-Fal-Key": "f", "X-ElevenLabs-Key": "e"})
    assert answer.status_code in (400, 404)
    assert not web.requests and not ugc._active


def test_an_actor_in_the_public_bucket_is_read_through_s3(monkeypatch):
    monkeypatch.setenv("AWS_S3_PUBLIC_BUCKET", "mine")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    asked = []
    fake = SimpleNamespace(get_object=lambda **k: asked.append(k) or {"Body": io.BytesIO(picture())})
    monkeypatch.setattr(storage, "_s3", lambda: fake)
    assert ugc._picked_actor("https://mine.s3.us-east-1.amazonaws.com/avatars/a.png").size == (300, 400)
    assert asked == [{"Bucket": "mine", "Key": "avatars/a.png"}]
    with pytest.raises(MediaError):
        ugc._picked_actor("https://mine.s3.us-east-1.amazonaws.com.evil.example/avatars/a.png")


@pytest.mark.parametrize("job", ["../../x", "..", "a" * 32, "A" * 32])
def test_retry_and_status_take_only_known_ids(api, job):
    headers = {"X-Fal-Key": "f", "X-ElevenLabs-Key": "e"}
    assert api.post("/api/saasshorts/generate", json={"retry_job_id": job}, headers=headers).status_code == 404
    assert api.post("/api/thumbnail/titles", json={"session_id": job, "message": "x"}).status_code == 404


def test_uploaded_actor_is_decoded_and_written_again(api, home):
    exif = Image.Exif()
    exif[0x010E] = "where I live"
    files = {"file": ("../../evil.php", picture(kind="JPEG", exif=exif), "image/png")}
    url = api.post("/api/saasshorts/actor-upload", files=files).json()["url"]
    stored = list((home / "ugc" / "actors").glob("*.jpg"))
    assert [p.name for p in stored] == [url.rsplit("/", 1)[1]]
    assert b"where I live" not in stored[0].read_bytes()
    assert api.get(url).headers["content-type"] == "image/jpeg"
    assert api.get("/api/saasshorts/actor-gallery").json()["images"][0]["url"] == url


def test_bad_images_are_refused(api, monkeypatch):
    def send(data):
        return api.post("/api/saasshorts/actor-upload", files={"file": ("a.png", data, "image/png")})

    assert send(b"<svg onload=alert(1)>" * 100).status_code == 400
    assert send(picture()[:200]).status_code == 400
    monkeypatch.setattr(common, "IMAGE_PIXELS", 1000)
    assert "pixels" in send(picture()).json()["detail"]
    monkeypatch.setattr(common, "IMAGE_LIMIT", 100)
    assert "larger" in send(picture()).json()["detail"]


# --- Storage and the public pages -------------------------------------------------------------------------------------


def test_nothing_is_uploaded_without_a_bucket(api, monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_s3", lambda: pytest.fail("S3 was used without a bucket"))
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    assert storage.backup([video], "clips") == 0
    with pytest.raises(MediaError, match="AWS_S3_PUBLIC_BUCKET"):
        storage.share(video, video, storage.Shared(video_id="x"))
    body = {"script": SCRIPT, "voice_id": "abcdefgh1234", "share_to_gallery": True}
    answer = api.post("/api/saasshorts/generate", json=body, headers={"X-Fal-Key": "f", "X-ElevenLabs-Key": "e"})
    assert answer.status_code == 400
    assert api.get("/api/saasshorts/gallery").json() == {"videos": [], "total": 0, "configured": False}
    assert "no public bucket" in api.get("/gallery").text
    assert api.get("/video/abc").status_code == 404


def test_gallery_pages_escape_everything_from_the_bucket(api, monkeypatch):
    evil = '"></script><script>alert(1)</script><!--'
    entry = dict.fromkeys(storage.Shared.model_fields, evil) | {"hashtags": [evil], "duration": 21.4}
    entry |= {
        "video_url": f"https://x.example/{evil}",
        "product_url": "javascript:alert(1)",
        "actor_url": "javascript:x",
    }
    objects = {f"videos/{name}/metadata.json": json.dumps(entry) for name in ('a"b', "plain")}
    objects["videos/broken/metadata.json"] = '{"title": 3}'
    pages = [{"Contents": [{"Key": key, "LastModified": i} for i, key in enumerate(objects)]}]
    fake = SimpleNamespace(
        get_paginator=lambda _: SimpleNamespace(paginate=lambda **_: pages),
        get_object=lambda Bucket, Key: {"Body": io.BytesIO(objects[Key].encode())},
    )
    monkeypatch.setenv("AWS_S3_PUBLIC_BUCKET", "mine")
    monkeypatch.setattr(storage, "_s3", lambda: fake)
    for path, count in (("/gallery", 2), ("/video/plain", 1)):
        answer = api.get(path)
        html = answer.text
        assert answer.status_code == 200
        assert "<script>" not in html and "<!--" not in html and "javascript:" not in html
        assert html.count("</script>") == 1 and "openshorts.app" not in html
        structured = html.split('<script type="application/ld+json">')[1].split("</script>")[0]
        assert evil in json.dumps(json.loads(structured), ensure_ascii=False).replace('\\"', '"')
        assert structured.count("ListItem") == count or path != "/gallery"
        assert "default-src 'none'" in answer.headers["content-security-policy"]
    assert api.get("/video/missing").status_code == 404


# --- Keys -------------------------------------------------------------------------------------------------------------


def test_the_header_wins_over_the_environment(monkeypatch):
    with pytest.raises(MediaError, match="key is missing"):
        common.key("fal", " ")
    monkeypatch.setenv("FAL_KEY", "server")
    assert common.key("fal", "") == "server"
    assert common.key("fal", "mine") == "mine"


def test_missing_packages_say_what_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "bs4", None)
    with pytest.raises(MediaError, match=r'pip install "openshorts\[cloud\]"'):
        common.cloud("bs4")


# --- AI Shorts --------------------------------------------------------------------------------------------------------


def test_the_prompt_asks_for_an_honest_presenter():
    analysis = ugc_script.Analysis(
        product_name="Acme", one_liner="", industry="", audience=[], problems=[], features=[], differentiators=[],
        competitors=[], pricing="", hooks=[],
    )  # fmt: skip
    for gender in ("female", "male", "any"):
        prompt = ugc_script.scripts_prompt(analysis, 3, "ugc", "en", gender).lower()
        assert "european" not in prompt and "blonde" not in prompt
        assert "not a customer" in prompt


def test_estimate_matches_the_models_that_run():
    premium = ugc_video.estimate(characters=300, broll=2, mode="premium", new_actor=True, seconds=20)
    assert premium["total"] == pytest.approx(0.03 + 0.024 + 1.124 + 0.09, abs=0.01)
    low = ugc_video.estimate(characters=300, broll=0, mode="lowcost", new_actor=False, seconds=30)
    assert low["total"] == pytest.approx(0.024 + 0.19 + 0.20, abs=0.01)


def test_pictures_are_shown_while_their_line_is_spoken():
    words = [Word(f" w{i}", 1 + i * 0.5, 1.4 + i * 0.5) for i in range(10)]
    spans = ugc_video.segment_spans(["a b c", "d e", "f g h i j"], words, 7)
    assert spans == [(0, 2.5), (2.5, 3.5), (3.5, 7)]
    assert ugc_video.segment_spans(["a", "b"], [], 4) == [(0, 2), (2, 4)]


def make_media(path, *source):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *source, str(path)], check=True)
    return path.read_bytes()


def wait_for(api, job_id):
    for _ in range(600):
        job = api.get(f"/api/saasshorts/status/{job_id}").json()
        if job["status"] != "processing":
            return job
        time.sleep(0.1)
    raise AssertionError("the job did not finish")


def test_a_video_is_made_survives_and_continues_after_a_failure(api, web, home, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    voice = make_media(tmp_path / "v.mp3", "-f", "lavfi", "-i", "sine=300:duration=2")
    head = make_media(tmp_path / "h.mp4", "-f", "lavfi", "-i", "color=blue:size=360x640:rate=25:duration=1.5")
    calls = []

    def queue(request):
        model = request.url.path[1:]
        calls.append(model)
        if model == ugc_video.KLING and calls.count(model) == 1:
            return httpx.Response(422, json={"detail": [{"loc": ["body"], "msg": "The face is not visible"}]})
        links = {"status_url": "https://queue.fal.run/s", "response_url": f"https://queue.fal.run/r/{model}"}
        return httpx.Response(200, json=links)

    for model in (ugc_video.FLUX, ugc_video.KLING):
        web.pages["POST", "queue.fal.run", f"/{model}"] = queue
    web.pages["GET", "queue.fal.run", "/s"] = httpx.Response(200, json={"status": "COMPLETED"})
    web.pages["GET", "queue.fal.run", f"/r/{ugc_video.FLUX}"] = httpx.Response(
        200, json={"images": [{"url": "https://cdn.example/p.png"}]}
    )
    web.pages["GET", "queue.fal.run", f"/r/{ugc_video.KLING}"] = httpx.Response(
        200, json={"video": {"url": "https://cdn.example/h.mp4"}}
    )
    web.pages["GET", "cdn.example", "/p.png"] = lambda _: httpx.Response(200, content=picture((540, 960)))
    web.pages["GET", "cdn.example", "/h.mp4"] = lambda _: httpx.Response(200, content=head)
    web.pages["POST", "rest.fal.ai", "/storage/upload/initiate"] = httpx.Response(
        200, json={"upload_url": "https://up.example/x", "file_url": "https://cdn.example/x"}
    )
    web.pages["PUT", "up.example", "/x"] = httpx.Response(200)
    web.pages["POST", "api.elevenlabs.io", "/v1/text-to-speech/abcdefgh1234"] = lambda _: httpx.Response(
        200, content=voice
    )
    words = [Word(" Still", 0.1, 0.5), Word(" typing", 0.5, 1.0), Word(" invoices?", 1.0, 1.8)]
    monkeypatch.setattr(ugc_video, "transcribe", lambda *_: Transcript("en", words))

    headers = {"X-Fal-Key": "fal-secret", "X-ElevenLabs-Key": "eleven-secret"}
    body = {"script": SCRIPT, "voice_id": "abcdefgh1234", "video_mode": "premium"}
    job_id = api.post("/api/saasshorts/generate", json=body, headers=headers).json()["job_id"]
    failed = wait_for(api, job_id)
    assert failed["status"] == "failed" and failed["error"] == "fal.ai refused: The face is not visible"

    paid = len(calls)
    assert api.post("/api/saasshorts/generate", json={"retry_job_id": job_id}, headers=headers).status_code == 202
    done = wait_for(api, job_id)
    assert done["status"] == "completed", done
    assert calls[paid:] == [ugc_video.KLING, ugc_video.FLUX, ugc_video.FLUX]  # the actor and the voice were kept
    assert done["result"]["gallery_video_id"] is None
    assert not ugc._active

    answer = api.get(done["result"]["video_url"])
    (tmp_path / "out.mp4").write_bytes(answer.content)
    info = ugc_video.media.probe(tmp_path / "out.mp4")
    assert (info.width, info.height, info.has_audio) == (1080, 1920, True)
    assert info.duration == pytest.approx(2, abs=0.15)
    assert [v["video_id"] for v in api.get("/api/saasshorts/videos").json()["videos"]] == [job_id]

    written = (home / "ugc" / job_id / "job.json").read_text() + caplog.text
    assert "fal-secret" not in written and "eleven-secret" not in written


def test_a_job_cut_off_by_a_restart_is_reported_as_failed(api, home):
    folder = home / "ugc" / ("b" * 32)
    folder.mkdir(parents=True)
    job = {"status": "processing", "stage": "head", "logs": [], "error": None, "result": None}
    (folder / "job.json").write_text(json.dumps(job))
    answer = api.get(f"/api/saasshorts/status/{'b' * 32}").json()
    assert answer["status"] == "failed" and "stopped" in answer["error"]


# --- YouTube Studio ---------------------------------------------------------------------------------------------------


@pytest.fixture
def talk(monkeypatch):
    spoken = [Sentence(f"Sentence {i}.", i * 30.0, i * 30.0 + 29, 0, 0) for i in range(8)]
    monkeypatch.setattr(thumbnails, "_transcribe", lambda session, url: ("en", spoken))


def test_titles_and_descriptions_need_no_gemini_key(api, talk, monkeypatch, home):
    answers = iter(
        [
            {
                "titles": ["x" * 120, "One", "Two"], "summary": "About things.",
                "recommended": [{"index": 2, "reason": "clear"}, {"index": 9, "reason": "no such title"}],
            },
            {"titles": ["Shorter"]},
            {
                "text": "Learn things.", "hashtags": ["#a b", ""],
                "chapters": [{"line": n, "title": f"Part {n}"} for n in (1, 4, 6, 99)],
            },
        ]
    )  # fmt: skip
    monkeypatch.setattr(llm, "ask", lambda *_, **__: next(answers))
    files = {"file": ("../../../evil.mp4", b"video", "video/mp4")}
    session = api.post("/api/thumbnail/upload", files=files).json()["session_id"]
    assert [p.name for p in (home / "thumbnails" / session).iterdir()] == ["source.mp4"]
    first = api.post("/api/thumbnail/analyze", data={"session_id": session}).json()
    assert first["titles"] == ["One", "Two"]
    assert first["recommended"] == [{"index": 1, "reason": "clear"}]
    refined = api.post("/api/thumbnail/titles", json={"session_id": session, "message": "shorter"}).json()
    assert refined["titles"] == ["Shorter"]
    described = api.post("/api/thumbnail/describe", json={"session_id": session, "title": "One"}).json()
    assert described["description"] == "Learn things.\n\n0:00 Part 1\n2:00 Part 4\n3:00 Part 6\n\n#ab"
    generated = api.post("/api/thumbnail/generate", data={"session_id": session, "title": "One"})
    assert generated.status_code == 400 and "Gemini key" in generated.json()["detail"]


def test_a_model_that_is_down_is_an_error_and_not_a_title(api, talk, monkeypatch):
    def down(*_, **__):
        raise llm.LLMUnavailable("Ollama is not running")

    monkeypatch.setattr(llm, "ask", down)
    answer = api.post("/api/thumbnail/analyze", files={"file": ("a.mp4", b"x", "video/mp4")})
    assert answer.status_code == 503 and answer.json() == {"detail": "Ollama is not running"}


def test_only_thumbnails_of_the_session_are_published(api, talk, monkeypatch, home):
    sent = []
    monkeypatch.setattr(publish, "send", lambda video, **k: sent.append((video, k)) or {"success": True})
    session, other = (
        api.post("/api/thumbnail/upload", files={"file": ("a.mp4", b"x", "video/mp4")}).json()["session_id"]
        for _ in range(2)
    )
    name = "c" * 32 + ".jpg"
    for folder in (session, other):
        (home / "thumbnails" / folder / name).write_bytes(picture(kind="JPEG"))
    (home / "secret.txt").write_text("secret")

    def post(url):
        data = {"session_id": session, "title": "T", "description": "D", "thumbnail_url": url, "user_id": "me"}
        return api.post("/api/thumbnail/publish", data=data, headers={"X-Upload-Post-Key": "k"})

    for url in (
        "/etc/passwd", "../../secret.txt", f"/thumbnails/{session}/../../secret.txt", f"/thumbnails/{other}/{name}",
        f"/thumbnails/{session}/source.mp4", f"/thumbnails/{session}/{'d' * 32}.jpg",
    ):  # fmt: skip
        assert post(url).status_code == 404, url
    assert not sent
    publish_id = post(f"/thumbnails/{session}/{name}").json()["publish_id"]
    assert api.get(f"/api/thumbnail/publish/status/{publish_id}").json()["status"] == "done"
    assert sent[0][1]["thumbnail"].name == name
    assert api.get(f"/thumbnails/{session}/source.mp4").status_code == 404
    assert api.get(f"/thumbnails/{session}/{name}").status_code == 200


def test_sessions_are_bounded_and_keep_paid_thumbnails(api, talk, home):
    ids = [
        api.post("/api/thumbnail/upload", files={"file": ("a.mp4", b"x", "video/mp4")}).json()["session_id"]
        for _ in range(2)
    ]
    thumbnails._sessions[ids[0]].transcript.result()
    (home / "thumbnails" / ids[0] / "t.jpg").write_bytes(b"x")
    for _ in range(thumbnails.MAX_SESSIONS):
        api.post("/api/thumbnail/titles", json={"title": "Mine"})
    assert len(thumbnails._sessions) == thumbnails.MAX_SESSIONS and ids[0] not in thumbnails._sessions
    assert [p.name for p in (home / "thumbnails" / ids[0]).iterdir()] == ["t.jpg"]


def test_a_link_to_this_network_is_not_downloaded(api, web):
    answer = api.post("/api/thumbnail/upload", data={"url": "http://127.0.0.1:8000/video.mp4"})
    assert answer.status_code == 400 and not thumbnails._sessions


# --- Publishing -------------------------------------------------------------------------------------------------------

UPLOAD = ("POST", "api.upload-post.com", "/api/upload")


def send(path, **changes):
    options = {"key": "secret", "user": "me", "platforms": ["tiktok", "youtube"], "title": "T", "description": "D"}
    return publish.send(path, **options | {"scheduled": None, "timezone": "UTC"} | changes)


def test_send_streams_the_file_and_sets_the_ai_label(web, tmp_path):
    video = tmp_path / "private name.mp4"
    video.write_bytes(b"movie")
    web.pages[UPLOAD] = httpx.Response(200, json={"success": True, "request_id": "r"})
    answer = send(video, scheduled="2999-01-01T09:00", timezone="Europe/Madrid", ai_generated=True)
    request = web.requests[0]
    body = request.content.decode()
    assert answer["request_id"] == "r"
    assert request.headers["authorization"] == "Apikey secret"
    assert "movie" in body and "private name" not in body and "secret" not in body
    assert 'name="is_ai_generated"\r\n\r\ntrue' in body
    assert "2999-01-01T09:00:00\r\n" in body and "Europe/Madrid" in body


def test_send_explains_failures(web, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    web.pages[UPLOAD] = httpx.Response(429, json={"message": "Monthly limit reached"})
    with pytest.raises(MediaError, match="Monthly limit reached"):
        send(video)
    web.pages[UPLOAD] = lambda _: (_ for _ in ()).throw(httpx.ReadTimeout("slow"))
    with pytest.raises(MediaError, match="too long"):
        send(video)
    for bad in ({"platforms": []}, {"platforms": ["myspace"]}, {"user": ""}, {"key": ""}, {"scheduled": "2001-01-01"}):
        with pytest.raises(MediaError):
            send(video, **bad)


def test_profiles(api, web):
    assert api.get("/api/social/user").status_code == 400
    accounts = {"tiktok": {"display_name": "x"}, "instagram": "", "youtube": None}
    web.pages["GET", "api.upload-post.com", "/api/uploadposts/users"] = httpx.Response(
        200, json={"success": True, "profiles": [{"username": "me", "social_accounts": accounts}, {}]}
    )
    answer = api.get("/api/social/user", headers={"X-Upload-Post-Key": "k"})
    assert answer.json() == {"profiles": [{"username": "me", "connected": ["tiktok"]}]}
