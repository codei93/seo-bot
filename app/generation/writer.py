"""Runs the blog-writing agent and parses its JSON draft.

Wraps the prompt assembly (`prompts`), the agent call (`openclaw`), and the
fragile part — coaxing a clean JSON object out of a model that likes to wrap
its answer in prose or stray fences. `extract_json` is pure and unit-tested
offline (`tests/test_parse.py`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from config import Config
from ..clients import openclaw
from ..models import CountryContext, Draft
from . import prompts
from .keywords import filter_rate_lines


# Matches a ```json ... ``` fenced block (the contract) — the happy path.
_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> dict:
    """Best-effort extraction of the draft JSON object from model output.

    Tries, in order: a fenced ```json block, then the first balanced `{...}`
    span. Raises ValueError if nothing parses, so `generate_draft` can retry.
    Pure function (no I/O) so it's cheap to unit-test against messy samples.
    """
    candidates: list[str] = []

    fenced = _FENCED_JSON.search(text)
    if fenced:
        candidates.append(fenced.group(1))

    first, last = text.find("{"), text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first : last + 1])

    for raw in candidates:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    raise ValueError("No parseable JSON object found in model output.")


def _to_draft(obj: dict) -> Draft:
    """Validate the parsed object against the contract and coerce to a Draft.

    Raises ValueError on missing/empty required keys so the caller treats it the
    same as a parse failure (retry, then skip).
    """
    missing = [k for k in prompts.REQUIRED_KEYS if not str(obj.get(k, "")).strip()]
    if missing:
        raise ValueError(f"Draft is missing required field(s): {', '.join(missing)}")
    return Draft(
        title=str(obj["title"]).strip(),
        meta_description=str(obj["meta_description"]).strip(),
        content=str(obj["content"]).strip(),
        category=str(obj["category"]).strip(),
        image_query=str(obj["image_query"]).strip(),
    )


def generate_draft(
    cfg: Config, ctx: CountryContext, all_categories: list[str], *, category: str, keyword: str
) -> Draft:
    """Run the agent for one country and return a validated Draft.

    *category* selects which product category the article is about — the
    caller (``main``) is responsible for picking one (random or CLI override)
    so the model doesn't default to Electronics every run. *keyword* is the
    article's title and SEO focus.

    One retry: if the first reply doesn't yield valid contract JSON, we append
    ``JSON_RETRY_NUDGE`` and ask again before giving up.
    """
    allowed_countries = [ctx.country.name]
    system = prompts.system_prompt(allowed_countries, all_categories, keyword=keyword)
    rate_lines = filter_rate_lines(ctx, category)
    user = prompts.user_prompt(
        ctx.country.name,
        ctx.country.currency_code,
        ctx.country.de_minimis_usd,
        rate_lines,
        category=category,
        keyword=keyword,
    )
    messages = [
        {"role": "user", "content": f"{system}\n\n{user}"},
    ]

    last_err: Exception | None = None
    for attempt in range(2):
        text = openclaw.chat(cfg, messages)
        try:
            return _to_draft(extract_json(text))
        except ValueError as err:
            last_err = err
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": prompts.JSON_RETRY_NUDGE})

    raise ValueError(
        f"Agent did not return valid draft JSON for {ctx.country.name} "
        f"after 2 attempts: {last_err}"
    )
