"""Settings, all read from the environment once."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

PACKAGE_DIR = Path(__file__).parent
FONTS_DIR = PACKAGE_DIR / "fonts"
MODELS_DIR = PACKAGE_DIR / "models"


def _list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    home: Path = field(default_factory=lambda: Path(os.environ.get("OPENSHORTS_HOME", "~/.openshorts")).expanduser())
    whisper_model: str = field(default_factory=lambda: os.environ.get("OPENSHORTS_WHISPER_MODEL", "auto"))
    ollama_host: str = field(default_factory=lambda: _ollama_url(os.environ.get("OLLAMA_HOST", "")))
    ollama_model: str = field(default_factory=lambda: os.environ.get("OLLAMA_MODEL", "qwen3.5:4b"))
    jobs: int = field(default_factory=lambda: max(1, int(os.environ.get("MAX_CONCURRENT_JOBS", "1"))))
    max_upload_mb: int = field(default_factory=lambda: int(os.environ.get("OPENSHORTS_MAX_UPLOAD_MB", "8192")))
    retention_hours: float = field(default_factory=lambda: float(os.environ.get("OPENSHORTS_RETENTION_HOURS", "0")))
    allowed_hosts: list[str] = field(
        default_factory=lambda: _list("OPENSHORTS_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
    )

    @property
    def projects_dir(self) -> Path:
        return self.home / "projects"


def _ollama_url(value: str) -> str:
    """OLLAMA_HOST is a bind address in Ollama's own configuration, so accept `0.0.0.0:11434` as well as a URL."""
    value = value.strip() or "http://127.0.0.1:11434"
    url = urlsplit(value if "://" in value else f"http://{value}")
    host = "127.0.0.1" if url.hostname in (None, "0.0.0.0", "::") else url.hostname
    port = url.port or (443 if url.scheme == "https" else 11434)
    return f"{url.scheme}://{f'[{host}]' if ':' in host else host}:{port}{url.path.rstrip('/')}"


settings = Settings()
