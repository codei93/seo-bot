"""Centralised configuration for the DutyBridge SEO bot.

Loads `seo-bot/.env` once and exposes a single `Config` object so every module
reads settings from the same place instead of poking at `os.environ` directly.
Per-site settings (brand, links, API endpoint) live in the bot's own database
(see `app/store.py`, connected to via `db_url` below); only secrets and
run-wide options are read here.
Validation lives in `Config.require()` — callers that actually need a value get
a clear error instead of a confusing `None` deep in an HTTP call.

LLM access is configured as a set of named *providers* plus an ordered
*fallback chain* per pipeline stage (see `ProviderConfig` and `app/clients/llm.py`).
With no `LLM_*` variables set, the only provider is OpenClaw — exactly the
behaviour the bot had before providers existed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load .env next to this file. `override=False` so real shell env wins in CI.
_ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(_ENV_PATH, override=False)

# Name of the always-present built-in provider (the OpenClaw agent gateway).
OPENCLAW = "openclaw"


@dataclass(frozen=True)
class ProviderConfig:
    """One LLM backend the bot can call.

    Every provider speaks the OpenAI chat-completions protocol, so adding one is
    configuration, not code. `kind` only changes how the request is shaped:

    - ``"openai"``   — a plain completion at ``{base_url}/chat/completions``
      (DeepSeek, Gemini's OpenAI-compatible endpoint, OpenRouter, Groq, Ollama…).
    - ``"openclaw"`` — the OpenClaw agent gateway (pins the backend model through
      the ``x-openclaw-model`` header and runs a full agent turn with tools).

    `supports_search` marks providers that can run a ``web_search`` tool. Only the
    OpenClaw agent can today; the research stage skips providers without it, since
    a plain model asked to "search the web" would invent SERP details.
    """

    name: str
    kind: str
    base_url: str
    api_key: str
    model: str
    timeout: int
    max_tokens: int | None
    supports_search: bool


@dataclass(frozen=True)
class Config:
    """Resolved settings for one bot run.

    Built once via `Config.load()`. Fields map 1:1 to `.env.example` keys.
    """

    db_url: str              # the bot's own database (app/store.py) — e.g. mysql+pymysql://...
    supabase_url: str
    supabase_service_key: str
    openclaw_url: str
    openclaw_token: str
    openclaw_model: str
    openclaw_timeout: int
    unsplash_key: str
    posts_per_run: int
    # LLM providers + per-stage fallback chains (names, tried in order).
    llm_providers: tuple[ProviderConfig, ...] = ()
    llm_research_chain: tuple[str, ...] = (OPENCLAW,)
    llm_write_chain: tuple[str, ...] = (OPENCLAW,)

    @staticmethod
    def load() -> "Config":
        """Read settings from the environment, applying documented defaults.

        Missing values are kept as empty strings rather than raising here — the
        bot tolerates a missing Unsplash key (posts just get no cover), so we
        defer hard failures to `require()` at the point of actual use.
        """
        openclaw_url = os.getenv("OPENCLAW_GATEWAY_URL", "http://127.0.0.1:18789").strip().rstrip("/")
        openclaw_token = os.getenv("OPENCLAW_GATEWAY_TOKEN", "").strip()
        openclaw_model = os.getenv("OPENCLAW_MODEL", "opencode/deepseek-v4-flash").strip()
        openclaw_timeout = int(os.getenv("OPENCLAW_TIMEOUT", "300"))

        openclaw = ProviderConfig(
            name=OPENCLAW,
            kind="openclaw",
            base_url=f"{openclaw_url}/v1",
            api_key=openclaw_token,
            model=openclaw_model,
            timeout=openclaw_timeout,
            max_tokens=None,
            supports_search=True,
        )
        default_chain = _csv(os.getenv("LLM_CHAIN", "")) or (OPENCLAW,)

        return Config(
            db_url=os.getenv("DATABASE_URL", "").strip(),
            supabase_url=os.getenv("SUPABASE_URL", "").strip(),
            supabase_service_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
            openclaw_url=openclaw_url,
            openclaw_token=openclaw_token,
            openclaw_model=openclaw_model,
            openclaw_timeout=openclaw_timeout,
            unsplash_key=os.getenv("UNSPLASH_ACCESS_KEY", "").strip(),
            posts_per_run=int(os.getenv("POSTS_PER_RUN", "3")),
            llm_providers=_load_providers(openclaw),
            llm_research_chain=_csv(os.getenv("LLM_RESEARCH_CHAIN", "")) or default_chain,
            llm_write_chain=_csv(os.getenv("LLM_WRITE_CHAIN", "")) or default_chain,
        )

    def require(self, *fields: str) -> None:
        """Raise a clear error if any named field is empty.

        Lets each module declare exactly which settings it depends on, e.g.
        `cfg.require("supabase_url", "supabase_service_key")` before a DB call.
        """
        missing = [f for f in fields if not getattr(self, f)]
        if missing:
            raise RuntimeError(
                "Missing required config: "
                + ", ".join(missing)
                + f". Set them in {_ENV_PATH} (see .env.example)."
            )


# ── LLM provider parsing ────────────────────────────────────────────────────


def _csv(value: str) -> tuple[str, ...]:
    """Split a comma list into lowercase names, dropping blanks and repeats."""
    seen: list[str] = []
    for part in value.split(","):
        name = part.strip().lower()
        if name and name not in seen:
            seen.append(name)
    return tuple(seen)


def _int(name: str, default: int) -> int:
    """Read an int env var, falling back to *default* when unset or malformed."""
    try:
        return int(os.getenv(name, "").strip())
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    """Read a boolean env var (1/true/yes/on), falling back to *default* when unset."""
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_key(name: str) -> str:
    """Provider name -> env-var segment, e.g. ``open-router`` -> ``OPEN_ROUTER``."""
    return re.sub(r"[^A-Z0-9]", "_", name.upper())


def _load_providers(openclaw: ProviderConfig) -> tuple[ProviderConfig, ...]:
    """Build the provider table: OpenClaw plus every name in ``LLM_PROVIDERS``.

    Each extra provider ``foo`` reads ``LLM_FOO_BASE_URL``, ``LLM_FOO_MODEL``,
    ``LLM_FOO_API_KEY`` and optionally ``LLM_FOO_TIMEOUT``, ``LLM_FOO_MAX_TOKENS``
    and ``LLM_FOO_SEARCH``. A provider with missing settings is still listed;
    `llm.chat` reports exactly what is missing if the chain ever reaches it.
    """
    providers = [openclaw]
    default_timeout = _int("LLM_TIMEOUT", 120)
    for name in _csv(os.getenv("LLM_PROVIDERS", "")):
        if name == OPENCLAW:
            continue
        prefix = f"LLM_{_env_key(name)}_"
        providers.append(
            ProviderConfig(
                name=name,
                kind="openai",
                base_url=os.getenv(prefix + "BASE_URL", "").strip().rstrip("/"),
                api_key=os.getenv(prefix + "API_KEY", "").strip(),
                model=os.getenv(prefix + "MODEL", "").strip(),
                timeout=_int(prefix + "TIMEOUT", default_timeout),
                max_tokens=_int(prefix + "MAX_TOKENS", 6000) or None,
                supports_search=_bool(prefix + "SEARCH", False),
            )
        )
    return tuple(providers)
