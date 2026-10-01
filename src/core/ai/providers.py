"""Who the Studio can talk to.

Two wire protocols cover every provider worth listing: OpenAI's Chat
Completions, which OpenRouter, Gemini, Mistral, Groq, DeepSeek, Ollama and LM
Studio all speak, and Anthropic's Messages. So a provider is a base URL, a
protocol and where its key comes from — no SDK per vendor.

The user's own list lives in the ``ai_providers`` preference as JSON. It never
holds a key: those are in the system keyring or the environment (see secrets).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace

OPENAI = "openai"
ANTHROPIC = "anthropic"


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    protocol: str
    base_url: str
    key_env: str = ""
    needs_key: bool = True
    local: bool = False
    # Shown under the key field: where to get one.
    key_url: str = ""


PRESETS: tuple[Provider, ...] = (
    Provider(
        "openrouter",
        "OpenRouter",
        OPENAI,
        "https://openrouter.ai/api/v1",
        "OPENROUTER_API_KEY",
        key_url="https://openrouter.ai/keys",
    ),
    Provider(
        "openai",
        "OpenAI",
        OPENAI,
        "https://api.openai.com/v1",
        "OPENAI_API_KEY",
        key_url="https://platform.openai.com/api-keys",
    ),
    Provider(
        "anthropic",
        "Anthropic",
        ANTHROPIC,
        "https://api.anthropic.com/v1",
        "ANTHROPIC_API_KEY",
        key_url="https://console.anthropic.com/settings/keys",
    ),
    Provider(
        "gemini",
        "Google Gemini",
        OPENAI,
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY",
        key_url="https://aistudio.google.com/apikey",
    ),
    Provider(
        "mistral",
        "Mistral",
        OPENAI,
        "https://api.mistral.ai/v1",
        "MISTRAL_API_KEY",
        key_url="https://console.mistral.ai/api-keys",
    ),
    Provider(
        "groq",
        "Groq",
        OPENAI,
        "https://api.groq.com/openai/v1",
        "GROQ_API_KEY",
        key_url="https://console.groq.com/keys",
    ),
    Provider(
        "deepseek",
        "DeepSeek",
        OPENAI,
        "https://api.deepseek.com/v1",
        "DEEPSEEK_API_KEY",
        key_url="https://platform.deepseek.com/api_keys",
    ),
    Provider(
        "ollama",
        "Ollama (local)",
        OPENAI,
        "http://localhost:11434/v1",
        needs_key=False,
        local=True,
    ),
    Provider(
        "lmstudio",
        "LM Studio (local)",
        OPENAI,
        "http://localhost:1234/v1",
        needs_key=False,
        local=True,
    ),
)

_PRESETS_BY_ID = {p.id: p for p in PRESETS}


def preset(provider_id: str) -> Provider | None:
    return _PRESETS_BY_ID.get(provider_id)


def load(raw: str) -> list[Provider]:
    """The user's providers from the ``ai_providers`` pref, in their order.

    A preset is stored by id alone, so a corrected base URL in a later build
    reaches people who added it earlier. Custom entries carry everything.
    Anything unreadable is skipped rather than raised: a bad pref must not keep
    the Studio from opening.
    """
    try:
        entries = json.loads(raw) if raw else []
    except ValueError:
        return []
    out: list[Provider] = []
    seen: set[str] = set()
    for entry in entries if isinstance(entries, list) else ():
        if isinstance(entry, str):
            entry = {"id": entry}
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("id") or "")
        if not pid or pid in seen:
            continue
        base = _PRESETS_BY_ID.get(pid)
        if base is None:
            url = str(entry.get("base_url") or "").rstrip("/")
            if not url.startswith(("http://", "https://")):
                continue
            base = Provider(
                pid,
                str(entry.get("label") or url),
                ANTHROPIC if entry.get("protocol") == ANTHROPIC else OPENAI,
                url,
                needs_key=bool(entry.get("needs_key", True)),
                local=_is_local(url),
            )
        seen.add(pid)
        out.append(base)
    return out


def dump(providers: list[Provider]) -> str:
    entries: list[object] = []
    for p in providers:
        if p.id in _PRESETS_BY_ID:
            entries.append(p.id)
        else:
            data = asdict(p)
            entries.append(
                {k: data[k] for k in ("id", "label", "protocol", "base_url", "needs_key")}
            )
    return json.dumps(entries)


def custom(label: str, base_url: str, protocol: str = OPENAI, needs_key: bool = True) -> Provider:
    url = base_url.strip().rstrip("/")
    slug = "".join(c if c.isalnum() else "-" for c in (label or url).lower()).strip("-")
    return Provider(
        f"custom-{slug or 'provider'}",
        label.strip() or url,
        protocol,
        url,
        needs_key=needs_key,
        local=_is_local(url),
    )


def with_base_url(provider: Provider, base_url: str) -> Provider:
    return replace(provider, base_url=base_url.rstrip("/"))


def _is_local(url: str) -> bool:
    host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    return host in {"localhost", "127.0.0.1", "::1", "[::1]"}


@dataclass(frozen=True)
class ModelInfo:
    id: str
    name: str = ""
    context: int = 0
    vision: bool | None = None  # None: the provider did not say
    # USD per million tokens, when the provider publishes it (OpenRouter does).
    price_in: float | None = None
    price_out: float | None = None

    @property
    def label(self) -> str:
        return self.name or self.id


def model_vision_guess(model_id: str) -> bool:
    """Whether a model can read images, when its provider will not say.

    Wrong in both directions sometimes; the cost of a wrong yes is one error
    message that says to switch images off, of a wrong no a text-only answer.
    """
    m = model_id.lower()
    if any(k in m for k in ("vision", "-vl", "vl-", "llava", "pixtral", "gemma3", "gemma-3")):
        return True
    if m.startswith(("claude-", "anthropic/claude", "gemini", "google/gemini")):
        return True
    if any(k in m for k in ("gpt-4o", "gpt-4.1", "gpt-5", "o3", "o4", "openai/gpt-4o")):
        return True
    return "mistral-medium" in m or "mistral-small-3" in m
