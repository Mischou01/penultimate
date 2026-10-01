"""Talking to a provider: streamed chat and the model list, over plain urllib.

No vendor SDK — two protocols, a few dozen lines each, and a dependency list
that stays what it was. Blocking by design: the Qt side runs it on a pool
thread (core/ai/task.py) and the phone or a test can call it directly.
"""

from __future__ import annotations

import base64
import json
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field

from . import secrets
from .providers import ANTHROPIC, ModelInfo, Provider, model_vision_guess

_ANTHROPIC_VERSION = "2023-06-01"
# Per socket operation, not per request: a long answer streams for minutes, but
# nothing should go this long without a byte. A local model loading into
# memory is the slow case.
_READ_TIMEOUT_S = 60.0
_LOCAL_READ_TIMEOUT_S = 180.0
_LIST_TIMEOUT_S = 15.0
_PROBE_TIMEOUT_S = 0.3
# The providers known to accept stream_options; a strict one (Mistral) answers
# an unknown field with a 422, so it is only sent where it is welcome.
_USAGE_IN_STREAM = {"openai", "openrouter", "groq", "deepseek"}


class AIError(Exception):
    """A failure worded for the person reading the panel."""


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant"
    text: str
    images: list[bytes] = field(default_factory=list)  # PNG bytes


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Delta:
    text: str = ""
    # Reasoning models stream their thinking first; the panel only says so.
    thinking: bool = False
    usage: Usage | None = None


# ── Requests ─────────────────────────────────────────────────────────


def _headers(provider: Provider) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "User-Agent": "Penultimate"}
    key = secrets.get_key(provider)
    if provider.needs_key and not key:
        raise AIError(f"No API key for {provider.label}. Add one in Settings › AI.")
    if provider.protocol == ANTHROPIC:
        headers["anthropic-version"] = _ANTHROPIC_VERSION
        if key:
            headers["x-api-key"] = key
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    if provider.id == "openrouter":
        headers["X-Title"] = "Penultimate"
        headers["HTTP-Referer"] = "https://github.com/Mischou01/penultimate"
    return headers


def _b64(png: bytes) -> str:
    return base64.b64encode(png).decode("ascii")


def openai_body(model: str, messages: list[Message], max_tokens: int, stream: bool) -> dict:
    out = []
    for m in messages:
        if m.images and m.role == "user":
            content: object = [{"type": "text", "text": m.text}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_b64(i)}"}}
                for i in m.images
            ]
        else:
            content = m.text
        out.append({"role": m.role, "content": content})
    body: dict = {"model": model, "messages": out, "stream": stream}
    if max_tokens:
        body["max_tokens"] = max_tokens
    return body


def anthropic_body(model: str, messages: list[Message], max_tokens: int, stream: bool) -> dict:
    system = "\n\n".join(m.text for m in messages if m.role == "system")
    out = []
    for m in messages:
        if m.role == "system":
            continue
        parts: list[dict] = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(i)}}
            for i in (m.images if m.role == "user" else ())
        ]
        parts.append({"type": "text", "text": m.text or "…"})
        out.append({"role": m.role, "content": parts})
    body: dict = {
        "model": model,
        "messages": out,
        "max_tokens": max_tokens or 4096,
        "stream": stream,
    }
    if system:
        body["system"] = system
    return body


def _open(provider: Provider, path: str, body: dict | None, timeout: float):
    url = f"{provider.base_url}/{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, headers=_headers(provider))
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise AIError(_http_message(provider, exc)) from None
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as exc:
        raise AIError(_network_message(provider, exc)) from None


def _http_message(provider: Provider, exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        payload = json.loads(exc.read().decode("utf-8", "replace") or "{}")
        err = payload.get("error", payload)
        detail = str(err.get("message") if isinstance(err, dict) else err or "")
    except Exception:
        pass
    detail = secrets.scrub(detail, provider)[:300]
    code = exc.code
    lower = detail.lower()
    if code in (401, 403):
        text = f"{provider.label} did not accept the API key."
    elif code == 402:
        text = f"{provider.label} says the account is out of credits."
    elif code == 404:
        text = f"{provider.label} does not know that model."
    elif code == 413 or ("context" in lower and ("length" in lower or "window" in lower)):
        text = "That is more than this model can read at once — remove some context."
    elif code == 429:
        wait = exc.headers.get("retry-after") if exc.headers else None
        text = f"{provider.label} is rate-limiting requests" + (
            f" — try again in {wait} s." if wait else " — try again in a moment."
        )
    elif code >= 500:
        text = f"{provider.label} had a problem on its side ({code})."
    else:
        text = f"{provider.label} refused the request ({code})."
    if detail and code not in (401, 403):
        text += f"\n{detail}"
    return text


def _network_message(provider: Provider, exc: Exception) -> str:
    if provider.local:
        return f"Could not reach {provider.label} at {provider.base_url} — is it running?"
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.timeout | TimeoutError):
        return f"{provider.label} took too long to answer."
    return f"Could not reach {provider.label}. Check the connection."


# ── Streaming ────────────────────────────────────────────────────────


def _sse(response, cancel: threading.Event | None) -> Iterator[tuple[str, str]]:
    """(event, data) pairs from a server-sent-events body."""
    event = ""
    data: list[str] = []
    for raw in response:
        if cancel is not None and cancel.is_set():
            return
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            event, data = "", []
        elif line.startswith(":"):
            continue  # a keep-alive comment (OpenRouter sends these)
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield event, "\n".join(data)


def stream(
    provider: Provider,
    model: str,
    messages: list[Message],
    *,
    max_tokens: int = 4096,
    cancel: threading.Event | None = None,
) -> Iterator[Delta]:
    timeout = _LOCAL_READ_TIMEOUT_S if provider.local else _READ_TIMEOUT_S
    if provider.protocol == ANTHROPIC:
        body = anthropic_body(model, messages, max_tokens, True)
        response = _open(provider, "messages", body, timeout)
        with response:
            yield from _anthropic_events(response, cancel)
        return
    body = openai_body(model, messages, max_tokens, True)
    if provider.id in _USAGE_IN_STREAM:
        body["stream_options"] = {"include_usage": True}
    response = _open(provider, "chat/completions", body, timeout)
    with response:
        yield from _openai_events(response, cancel)


def _openai_events(response, cancel) -> Iterator[Delta]:
    try:
        for _event, data in _sse(response, cancel):
            if data == "[DONE]":
                return
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if "error" in chunk:
                err = chunk["error"]
                raise AIError(str(err.get("message") if isinstance(err, dict) else err))
            usage = chunk.get("usage")
            if usage:
                yield Delta(
                    usage=Usage(
                        int(usage.get("prompt_tokens") or 0),
                        int(usage.get("completion_tokens") or 0),
                    )
                )
            for choice in chunk.get("choices") or ():
                delta = choice.get("delta") or {}
                text = delta.get("content")
                if text:
                    yield Delta(text=text)
                elif delta.get("reasoning") or delta.get("reasoning_content"):
                    yield Delta(thinking=True)
    except (socket.timeout, TimeoutError):
        raise AIError("The answer stopped arriving — the provider went quiet.") from None


def _anthropic_events(response, cancel) -> Iterator[Delta]:
    usage = Usage()
    try:
        for event, data in _sse(response, cancel):
            try:
                payload = json.loads(data)
            except ValueError:
                continue
            kind = payload.get("type") or event
            if kind == "message_start":
                u = (payload.get("message") or {}).get("usage") or {}
                usage.input_tokens = int(u.get("input_tokens") or 0)
            elif kind == "content_block_delta":
                delta = payload.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield Delta(text=delta["text"])
                elif delta.get("type") == "thinking_delta":
                    yield Delta(thinking=True)
            elif kind == "message_delta":
                u = payload.get("usage") or {}
                usage.output_tokens = int(u.get("output_tokens") or 0)
            elif kind == "message_stop":
                yield Delta(usage=usage)
                return
            elif kind == "error":
                err = payload.get("error") or {}
                raise AIError(str(err.get("message") or "The provider reported an error."))
    except (socket.timeout, TimeoutError):
        raise AIError("The answer stopped arriving — the provider went quiet.") from None


def complete(provider: Provider, model: str, messages: list[Message], **kw) -> str:
    return "".join(d.text for d in stream(provider, model, messages, **kw))


# ── Models ───────────────────────────────────────────────────────────


def list_models(provider: Provider) -> list[ModelInfo]:
    """The provider's models, best described first. Raises AIError."""
    with _open(provider, "models", None, _LIST_TIMEOUT_S) as response:
        try:
            payload = json.load(response)
        except ValueError:
            raise AIError(f"{provider.label} sent a model list this app cannot read.") from None
    rows = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        rows = payload.get("models", []) if isinstance(payload, dict) else []
    models = [m for m in (_model_info(row) for row in rows) if m is not None]
    models.sort(key=lambda m: m.label.lower())
    return models


def _model_info(row: object) -> ModelInfo | None:
    if not isinstance(row, dict):
        return None
    mid = str(row.get("id") or row.get("name") or "").removeprefix("models/")
    if not mid or any(k in mid for k in ("embed", "whisper", "tts", "dall-e", "moderation")):
        return None
    vision = None
    arch = row.get("architecture")
    if isinstance(arch, dict) and isinstance(arch.get("input_modalities"), list):
        vision = "image" in arch["input_modalities"]
    if vision is None:
        vision = model_vision_guess(mid)
    price_in = price_out = None
    pricing = row.get("pricing")
    if isinstance(pricing, dict):
        try:
            price_in = float(pricing.get("prompt")) * 1_000_000
            price_out = float(pricing.get("completion")) * 1_000_000
        except (TypeError, ValueError):
            pass
    try:
        context = int(row.get("context_length") or 0)
    except (TypeError, ValueError):
        context = 0
    name = str(row.get("display_name") or row.get("name") or "")
    return ModelInfo(mid, "" if name == mid else name, context, vision, price_in, price_out)


def probe_local(provider: Provider) -> int:
    """How many models a local server offers; 0 when nothing answers."""
    try:
        request = urllib.request.Request(f"{provider.base_url}/models")
        with urllib.request.urlopen(request, timeout=_PROBE_TIMEOUT_S) as response:
            payload = json.load(response)
        return len(payload.get("data") or [])
    except Exception:
        return 0


def cost(model: ModelInfo | None, usage: Usage | None) -> float | None:
    if model is None or usage is None or model.price_in is None or model.price_out is None:
        return None
    return (usage.input_tokens * model.price_in + usage.output_tokens * model.price_out) / 1e6
