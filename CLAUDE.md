# OpenShorts

Turns long videos into vertical clips on the user's own computer. Python package in `openshorts/`, React app in `dashboard/` (built into `openshorts/web/`, which is not tracked).

- Checks: `uv run ruff check . && uv run ruff format --check . && uv run pytest`, and `cd dashboard && npm run lint && npm run build`.
- Develop the web app: `uv run openshorts serve` and `npm --prefix dashboard run dev` (proxies to port 5175; `OPENSHORTS_API` changes that).
- A clip is a list of decisions in `project.json` (`studio.Clip`). Every edit renders again from the source file. Never re-encode a finished clip.
- `render.py` draws captions with Pillow; `dashboard/src/studio/Player.jsx` draws the same styles in CSS for the live preview. Change both, using the numbers in `captions.STYLES`.
- Making clips must work with no key and, without Ollama, by rules. The only network calls in that path are model downloads, a pasted link and the dubbing voice.
- `openshorts/extras/` holds the tools that need paid services. Keys arrive per request in `X-*-Key` headers; never write them to disk or logs. Fetch user-given links only through `extras.common`.
- `models/lr_asd_talkset.onnx` is exported by `tools/export_asd.py`. Its input is log-mel MFCC at 100 per second and 112 px grey faces at 25 per second.
