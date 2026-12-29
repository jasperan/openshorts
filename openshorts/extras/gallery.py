"""The two public pages: a gallery of shared videos, and one page per video.

Everything on them comes from files in a bucket, so all of it is escaped and no script runs on the page.
"""

import json
from html import escape
from urllib.parse import quote, urlsplit

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from . import storage
from .storage import Shared

router = APIRouter()

HEADERS = {
    "Content-Security-Policy": "default-src 'none'; img-src https:; media-src https:; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
}
STYLE = """
*{margin:0;box-sizing:border-box}
body{background:#0b0b0d;color:#f2f2f0;font:15px/1.6 'Inter Tight',Inter,system-ui,sans-serif}
a{color:inherit}
a:focus-visible{outline:2px solid #f2f2f0;outline-offset:2px}
header,main{max-width:1120px;margin:0 auto;padding:20px}
header{display:flex;gap:20px;align-items:baseline;border-bottom:1px solid #26262a}
header a{text-decoration:none}
header strong{font-weight:600}
header strong::before{content:'';display:inline-block;width:8px;height:8px;margin-right:8px;background:#d9352c}
h1{font-size:24px;font-weight:500;line-height:1.3;overflow-wrap:anywhere}
h2{font-size:13px;font-weight:500;color:#a3a3a7;margin:20px 0 4px}
p,.muted{overflow-wrap:anywhere}
.muted{color:#a3a3a7;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:16px;margin-top:24px}
.card{display:block;background:#131315;border:1px solid #26262a;border-radius:12px;overflow:hidden;text-decoration:none}
.card:hover{border-color:#a3a3a7}
.card img,.blank{display:block;width:100%;aspect-ratio:9/16;object-fit:cover;background:#000}
.card div{padding:10px 12px}
.card h2{color:#f2f2f0;font-size:14px;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.empty{background:#131315;border:1px solid #26262a;border-radius:12px;padding:32px;margin-top:24px}
.video{display:grid;grid-template-columns:minmax(0,360px) minmax(0,1fr);gap:32px}
.video video{width:100%;aspect-ratio:9/16;background:#000;border-radius:12px}
@media(max-width:720px){.video{grid-template-columns:minmax(0,1fr)}}
"""


@router.get("/gallery", response_class=HTMLResponse)
def gallery() -> HTMLResponse:
    videos = storage.shared_videos()
    if not storage.public_bucket():
        body = _empty(
            "There is no public gallery", "This server has no public bucket. Set AWS_S3_PUBLIC_BUCKET to use one."
        )
    elif not videos:
        body = _empty("The gallery is empty", "Videos appear here when someone shares them from AI Shorts.")
    else:
        body = f'<div class="grid">{"".join(map(_card, videos))}</div>'
    data = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "numberOfItems": len(videos),
        "itemListElement": [
            {"@type": "ListItem", "position": i, "url": _page_url(v), "name": v.title} for i, v in enumerate(videos, 1)
        ],
    }
    head = '<h1>Shared videos</h1><p class="muted">The people in these videos are AI-generated.</p>'
    return _page("Shared videos", head + body, data)


@router.get("/video/{video_id}", response_class=HTMLResponse)
def video(video_id: str) -> HTMLResponse:
    if not storage.public_bucket():
        text = "This server has no public bucket, so it has no public videos."
        return _page("Video", _empty("There is no public gallery", text), None, status=404)
    v = storage.shared_video(video_id)
    data = {
        "@context": "https://schema.org",
        "@type": "VideoObject",
        "name": v.title,
        "description": v.caption,
        "thumbnailUrl": _link(v.actor_url),
        "contentUrl": _link(v.video_url),
        "uploadDate": v.created_at,
        "duration": f"PT{_seconds(v)}S",
        "inLanguage": v.language,
    }
    sections = [("Caption", " ".join([v.caption, *v.hashtags]).strip()), ("Script", v.full_narration)]
    text = "".join(f"<h2>{name}</h2><p>{escape(value)}</p>" for name, value in sections if value)
    if link := _link(v.product_url):
        name = escape(v.product_name or link)
        text += f'<h2>Product</h2><p><a href="{escape(link)}" rel="noopener nofollow ugc">{name}</a></p>'
    body = (
        f'<div class="video"><video src="{escape(_link(v.video_url))}" poster="{escape(_link(v.actor_url))}" controls '
        f'playsinline preload="metadata"></video><div><h1>{escape(v.title or "Untitled")}</h1>'
        f'<p class="muted">{_seconds(v)} seconds. The person in this video is AI-generated.</p>{text}</div></div>'
    )
    return _page(v.title or "Untitled", body, data, language=v.language)


def _card(v: Shared) -> str:
    poster = _link(v.actor_url)
    picture = f'<img src="{escape(poster)}" alt="" loading="lazy">' if poster else '<span class="blank"></span>'
    return (
        f'<a class="card" href="{escape(_page_url(v))}">{picture}<div><h2>{escape(v.title or "Untitled")}</h2>'
        f'<p class="muted">{_seconds(v)} s {escape(v.product_name)}</p></div></a>'
    )


def _seconds(v: Shared) -> int:
    return round(v.duration) if 0 <= v.duration < 86_400 else 0


def _page_url(v: Shared) -> str:
    return f"/video/{quote(v.video_id, safe='')}"


def _link(url: str) -> str:
    """The URL if it is a web address. Anything else, such as javascript:, becomes empty."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme in ("http", "https") and parts.netloc else ""


def _empty(title: str, text: str) -> str:
    return f'<div class="empty"><h2>{escape(title)}</h2><p>{escape(text)}</p></div>'


def _page(title: str, body: str, data: dict | None, *, language: str = "en", status: int = 200) -> HTMLResponse:
    # "<" never appears in the JSON, so no value can close the script element or open a comment.
    structured = json.dumps(data).replace("<", "\\u003c") if data else ""
    script = f'<script type="application/ld+json">{structured}</script>' if data else ""
    return HTMLResponse(
        f'<!DOCTYPE html><html lang="{escape(language)}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)} | OpenShorts</title>'
        f"<style>{STYLE}</style>{script}</head><body>"
        f'<header><a href="/"><strong>OpenShorts</strong></a><a class="muted" href="/gallery">Gallery</a></header>'
        f"<main>{body}</main></body></html>",
        status,
        HEADERS,
    )
