"""Structured answers from a local Ollama model."""

import json

import httpx

from .config import settings


class LLMUnavailable(RuntimeError):
    """Ollama is not running or the model is not pulled. The message says which."""


def status() -> dict:
    """What the interface shows about the model, without raising."""
    model = settings.ollama_model
    try:
        response = httpx.get(f"{settings.ollama_host}/api/tags", timeout=3)
        response.raise_for_status()
        names = [m["name"] for m in response.json().get("models", [])]
    except (httpx.HTTPError, ValueError, KeyError):
        return {"running": False, "model": model, "ready": False, "host": settings.ollama_host}
    ready = model in names or f"{model}:latest" in names
    return {"running": True, "model": model, "ready": ready, "host": settings.ollama_host}


def require() -> None:
    state = status()
    if not state["running"]:
        raise LLMUnavailable(f"Ollama is not running at {state['host']}")
    if not state["ready"]:
        raise LLMUnavailable(f"The model is missing. Run: ollama pull {state['model']}")


def ask(prompt: str, schema: dict, *, temperature: float = 0.2, max_tokens: int = 2048) -> dict:
    """Return an object that matches `schema`. Ollama constrains the sampling, so the shape is guaranteed."""
    # About 3 characters per token is pessimistic for most languages; a short context would silently drop the prompt.
    context = min(32_768, max(4096, len(prompt) // 3 + max_tokens + 512))
    try:
        response = httpx.post(
            f"{settings.ollama_host}/api/chat",
            json={
                "model": settings.ollama_model,
                "messages": [{"role": "user", "content": prompt}],
                "format": schema,
                "think": False,
                "stream": False,
                "options": {"temperature": temperature, "num_ctx": context, "num_predict": max_tokens, "seed": 7},
            },
            timeout=httpx.Timeout(600, connect=5),
        )
        response.raise_for_status()
        return json.loads(response.json()["message"]["content"])
    except httpx.HTTPStatusError as error:
        raise LLMUnavailable(f"Ollama answered {error.response.status_code}: {error.response.text[:200]}") from error
    except httpx.HTTPError as error:
        raise LLMUnavailable(f"Ollama did not answer: {error}") from error
    except (ValueError, KeyError) as error:
        raise LLMUnavailable("The model's answer was cut off before it was complete") from error
