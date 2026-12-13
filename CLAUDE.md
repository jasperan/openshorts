# OpenShorts

AI vertical-video clipper: FastAPI `app.py` queues jobs and runs `main.py` as a subprocess; React dashboard in `dashboard/`; SaaSShorts UGC generator in `saasshorts.py`.
Tests: `.venv/bin/python -m unittest discover -p 'test_*.py'` (stdlib unittest; pytest is not a project dependency). Dashboard: `cd dashboard && npm run lint && npm run build`.
`test_pipeline.py` needs a live backend (pytest would collect and fail it) and `verify_*.py` are hook-image smoke scripts: run them directly with `python <file>.py`.
`main.py` loads cv2, torch and YOLO weights at import, so tests cannot import it; importing `app` creates `uploads/` and `output/` in the cwd, so run app tests from a temp dir.
Gemini, ElevenLabs, fal.ai and Upload-Post keys arrive per request from the browser (`X-*-Key` headers or the request body); never write them to disk or logs.
