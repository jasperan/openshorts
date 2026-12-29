import dataclasses
import json

import pytest
from fastapi.testclient import TestClient

from openshorts import server, studio
from openshorts.config import _ollama_url


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "settings", dataclasses.replace(studio.settings, home=tmp_path))
    monkeypatch.setattr(studio.Studio, "start", lambda *_: None)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-leak")
    with TestClient(server.app, base_url="http://localhost") as c:
        yield c


def test_other_names_for_this_machine_are_refused(client):
    assert client.get("/api/projects", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/projects", headers={"Host": "127.0.0.1:5175"}).status_code == 200


def test_other_websites_cannot_send_forms(client):
    form = {"url": "https://example.com/v"}
    assert client.post("/api/projects", data=form, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/projects", data=form, headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/projects", data=form, headers={"Origin": "http://localhost"}).status_code == 201
    assert client.post("/api/projects", data=form).status_code == 201


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x/y", "--exec=rm", "javascript:alert(1)"])
def test_only_web_links_are_accepted(client, url):
    answer = client.post("/api/projects", data={"url": url})
    assert answer.status_code == 400
    assert "https://" in answer.json()["detail"]


def test_uploads_keep_only_a_known_suffix(client, tmp_path):
    answer = client.post("/api/projects", files={"file": ("../../etc/My talk.MP4", b"data", "video/mp4")})
    assert answer.status_code == 201
    assert answer.json()["title"] == "My talk"
    assert [p.name for p in tmp_path.rglob("source*")] == ["source.mp4"]
    assert client.post("/api/projects", files={"file": ("run.sh", b"data", "video/mp4")}).status_code == 400


def test_a_file_and_a_link_together_or_neither_is_an_error(client):
    assert client.post("/api/projects").status_code == 400
    both = client.post("/api/projects", data={"url": "https://x.com"}, files={"file": ("a.mp4", b"1")})
    assert both.status_code == 400


def test_the_environment_never_reaches_disk_or_the_api(client, tmp_path):
    project = client.post("/api/projects", data={"url": "https://example.com/v"}).json()
    everything = json.dumps(client.get(f"/api/projects/{project['id']}").json()) + json.dumps(
        client.get("/api/system").json()
    )
    everything += "".join(p.read_text() for p in tmp_path.rglob("*.json"))
    assert "do-not-leak" not in everything


def test_media_is_limited_to_media(client, tmp_path):
    project = client.post("/api/projects", files={"file": ("a.mp4", b"0123456789")}).json()
    base = f"/media/{project['id']}"
    assert client.get(f"{base}/project.json").status_code == 404
    assert client.get(f"{base}/..%2F..%2Fx.mp4").status_code == 404
    part = client.get(f"{base}/source.mp4", headers={"Range": "bytes=2-4"})
    assert part.status_code == 206
    assert part.content == b"234"


def test_errors_are_readable(client):
    assert client.get("/api/projects/nope").json() == {"detail": "No such project"}
    assert client.get("/api/whatever").status_code == 404
    bad = client.post("/api/projects", data={"url": "https://x.com", "min_length": 60, "max_length": 30})
    assert "shorter" in bad.json()["detail"]


@pytest.mark.parametrize(
    ("value", "url"),
    [
        ("", "http://127.0.0.1:11434"), ("0.0.0.0:11434", "http://127.0.0.1:11434"), ("box", "http://box:11434"),
        ("https://llm.example", "https://llm.example:443"), ("http://host.docker.internal:11434/", "http://host.docker.internal:11434"),
        ("http://[::1]:9", "http://[::1]:9"),
    ],
)  # fmt: skip
def test_ollama_addresses(value, url):
    assert _ollama_url(value) == url
