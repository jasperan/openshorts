# The web app
FROM node:22-slim AS web
WORKDIR /src/dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci
COPY dashboard ./
RUN npm run build

FROM python:3.12-slim
# The Noto fonts draw captions in scripts the bundled fonts do not cover. Node solves YouTube's player challenges.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg fontconfig fonts-noto-core fonts-noto-cjk nodejs \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1 PATH=/app/.venv/bin:$PATH
# "--extra cloud --extra gpu" adds the NVIDIA libraries. docker-compose.gpu.yml sets it.
ARG EXTRAS="--extra cloud"
COPY pyproject.toml uv.lock README.md LICENSE THIRD_PARTY.md ./
RUN uv sync --frozen --no-dev --no-install-project $EXTRAS
COPY openshorts ./openshorts
COPY --from=web /src/openshorts/web ./openshorts/web
RUN uv sync --frozen --no-dev --no-editable $EXTRAS
# The one dependency that must not stay at the locked version: sites change, and old versions stop working.
RUN uv pip install --upgrade yt-dlp

RUN useradd --create-home --uid 1000 app && mkdir /data && chown app:app /data
USER app
ENV OPENSHORTS_HOME=/data HF_HOME=/data/models PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 5175
HEALTHCHECK --start-period=20s CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:5175/api/projects', timeout=4)"]
CMD ["openshorts", "serve", "--host", "0.0.0.0", "--no-browser"]
