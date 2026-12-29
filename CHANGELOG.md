# Changelog

## 3.0.0

A rewrite of the clip maker. Projects made with 2.x are not read by this version.

### New

- The frame follows whoever is speaking, using an audio-visual speaker model instead of the largest face. Conversations can be stacked in a split screen, and call recordings are cut along their tiles.
- Clips are edited by their transcript: select words to trim, cut or correct them.
- Clips are 1080 × 1920 and encoded once from the source. Before, every subtitle, hook or edit encoded the last result again.
- Five caption styles, drawn the same on every system, with a live preview.
- The model reads the whole transcript. Before, it saw the first 2,000 characters.
- Long pauses are cut, loudness is set to -14 LUFS, and a subtitle file is written next to each clip.
- Dubbing lines each sentence up with the original and recaptions the clip.
- `openshorts clip`, `openshorts serve` and `openshorts doctor`. Projects survive a restart.

### Security

- 2.x wrote its whole environment, including AWS keys and YouTube cookies, into `output/jobs.json` and served that folder over HTTP. **If you ran 2.x where others could reach it, replace those credentials.**
- Uploads no longer fall back to buckets named in the source code when none is configured.
- Path traversal in three endpoints and requests to private addresses while reading product pages are closed.
- The server listens on 127.0.0.1 and refuses requests sent by other websites.
- The analytics script from the upstream project is gone.

### Moving from 2.x

| 2.x | 3.0 |
|---|---|
| `python main.py -i talk.mp4 -o out` | `openshorts clip talk.mp4 -o out` |
| Dashboard on 5175, API on 8000 | One server on 5175 |
| `POST /api/process`, `GET /api/status/{id}` | `POST /api/projects`, `GET /api/projects/{id}` |
| `/api/subtitle`, `/api/hook`, `/api/translate` | `PATCH /api/projects/{id}/clips/{clip}` |
| `/api/edit` (effects written by a model) | Removed. A slight zoom hides the cuts instead |
| Files deleted after an hour | Kept, unless `OPENSHORTS_RETENTION_HOURS` is set |
| `requirements.txt` | `pyproject.toml` and `uv.lock` |
