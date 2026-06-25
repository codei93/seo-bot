"""Centralised configuration for the DutyBridge SEO bot.

Loads `seo-bot/.env` once and exposes a single `Config` object so every module
reads settings from the same place instead of poking at `os.environ` directly.
Validation lives in `Config.require()` — callers that actually need a value get
a clear error instead of a confusing `None` deep in an HTTP call.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load .env next to this file. `override=False` so real shell env wins in CI.
_ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(_ENV_PATH, override=False)


@dataclass(frozen=True)
class Config:
    """Resolved settings for one bot run.

    Built once via `Config.load()`. Fields map 1:1 to `.env.example` keys.
    """

    supabase_url: str
    supabase_service_key: str
    openclaw_url: str
    openclaw_token: str
    openclaw_model: str
    openclaw_timeout: int
    unsplash_key: str
    site_url: str
    revalidation_token: str
    posts_per_run: int
    post_author: str

    @staticmethod
    def load() -> "Config":
        """Read settings from the environment, applying documented defaults.

        Missing values are kept as empty strings rather than raising here — the
        bot tolerates a missing Unsplash key (posts just get no cover), so we
        defer hard failures to `require()` at the point of actual use.
        """
        return Config(
            supabase_url=os.getenv("SUPABASE_URL", "").strip(),
            supabase_service_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
            openclaw_url=os.getenv("OPENCLAW_GATEWAY_URL", "http://127.0.0.1:18789").strip().rstrip("/"),
            openclaw_token=os.getenv("OPENCLAW_GATEWAY_TOKEN", "").strip(),
            openclaw_model=os.getenv("OPENCLAW_MODEL", "opencode/deepseek-v4-flash").strip(),
            openclaw_timeout=int(os.getenv("OPENCLAW_TIMEOUT", "300")),
            unsplash_key=os.getenv("UNSPLASH_ACCESS_KEY", "").strip(),
            site_url=os.getenv("SITE_URL", "https://dutypricing.com").strip().rstrip("/"),
            revalidation_token=os.getenv("REVALIDATION_TOKEN", "").strip(),
            posts_per_run=int(os.getenv("POSTS_PER_RUN", "3")),
            post_author=os.getenv("POST_AUTHOR", "DutyBridge").strip() or "DutyBridge",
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
