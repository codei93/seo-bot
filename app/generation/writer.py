"""Runs the blog-writing agent and parses its richer JSON draft.

Wraps prompt assembly (`prompts`), the agent call (`openclaw`), and the fragile
part — coaxing a clean, contract-valid object out of a weak model. The contract
now carries `tldr`, `keyword_cluster`, and `faqs[]` on top of the original flat
fields. Non-critical fields soft-degrade rather than binning an otherwise good
body: a missing/short cluster falls back to the Python-built one, a missing tldr
is derived from the content, and FAQs accept `MIN_FAQS` on the retry pass.

`extract_json` and the coercion helpers are pure and unit-tested offline
(`tests/test_parse.py`).
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING

from config import Config
from ..clients import openclaw
from ..models import CountryContext, Draft, LinkContext, ResearchResult
from . import keywords as keywords_mod
from . import links as links_mod
from . import prompts
from .keywords import filter_rate_lines
from .references import Refs, default_refs

if TYPE_CHECKING:
    pass


# Matches a ```json ... ``` fenced block (the contract) — the happy path.
_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


class FaqsShortfall(ValueError):
    """Raised when a draft parses cleanly but has fewer than the required FAQs."""


class KeywordShortfall(ValueError):
    """Raised when a draft omits one or more REQUIRED secondary keywords.

    Carries the list of still-missing phrases so the caller can nudge the model
    with the specifics (or, on the final pass, backfill them into FAQs).
    """

    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(f"Draft is missing required keyword(s): {', '.join(missing)}")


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


def _coerce_faqs(value) -> tuple[dict, ...]:
    """Return only well-formed FAQ entries: {question, answer} both non-empty."""
    if not isinstance(value, list):
        return ()
    out: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        q = str(item.get("question", "")).strip()
        a = str(item.get("answer", "")).strip()
        if q and a:
            out.append({"question": q, "answer": a})
    return tuple(out)


def _coerce_cluster(value, fallback: tuple[str, ...]) -> tuple[str, ...]:
    """Coerce the model's cluster to a clean tuple, falling back when unusable."""
    if isinstance(value, list):
        cleaned = tuple(str(x).strip() for x in value if str(x).strip())
        if len(cleaned) >= 4:
            return cleaned[:6]
    return fallback


def _derive_tldr(content: str) -> str:
    """Fallback TL;DR: the first 1-2 sentences of the body."""
    text = re.sub(r"^#+.*$", "", content, flags=re.MULTILINE).strip()
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(sentences[:2]).strip()


def _to_draft(
    obj: dict,
    *,
    fallback_cluster: tuple[str, ...] = (),
    allowed_urls: set[str] | None = None,
    min_faqs: int = prompts.MIN_FAQS,
    required_keywords: tuple[str, ...] = (),
) -> Draft:
    """Validate the parsed object against the contract and coerce to a Draft.

    Raises ValueError on a missing/empty *hard* field (title, meta, content,
    category, image_query). `tldr` is derived if absent; `keyword_cluster` falls
    back to `fallback_cluster`. FAQs are coerced and, if fewer than `min_faqs`
    valid entries remain, a `FaqsShortfall` is raised so the caller can nudge
    for more before soft-degrading. When `allowed_urls` is given, links in the
    body whose URL isn't allowed are stripped. When `required_keywords` is given,
    any phrase absent from the body+tldr+FAQs raises `KeywordShortfall` so the
    caller can nudge (and, as a last resort, backfill it into a FAQ).
    """
    hard = ("title", "meta_description", "content", "category", "image_query")
    missing = [k for k in hard if not str(obj.get(k, "")).strip()]
    if missing:
        raise ValueError(f"Draft is missing required field(s): {', '.join(missing)}")

    content = str(obj["content"]).strip()
    if allowed_urls is not None:
        content, _ = links_mod.validate_links(content, allowed_urls)

    faqs = _coerce_faqs(obj.get("faqs"))
    if len(faqs) < min_faqs:
        raise FaqsShortfall(f"Draft has {len(faqs)} valid FAQ(s); need at least {min_faqs}.")

    tldr = str(obj.get("tldr", "")).strip() or _derive_tldr(content)

    missing_kw = keywords_mod.missing_keywords(content, tldr, faqs, required_keywords)
    if missing_kw:
        raise KeywordShortfall(missing_kw)

    cluster = _coerce_cluster(obj.get("keyword_cluster"), fallback_cluster)

    return Draft(
        title=str(obj["title"]).strip(),
        meta_description=str(obj["meta_description"]).strip(),
        content=content,
        category=str(obj["category"]).strip(),
        image_query=str(obj["image_query"]).strip(),
        tldr=tldr,
        keyword_cluster=cluster,
        faqs=faqs,
    )


def generate_draft(
    cfg: Config,
    ctx: CountryContext,
    all_categories: list[str],
    *,
    category: str,
    keyword: str,
    research: ResearchResult,
    cluster: list[str],
    links: LinkContext,
    refs: Refs | None = None,
    required_keywords: tuple[str, ...] = (),
) -> Draft:
    """Run the write agent for one article and return a validated Draft.

    Consumes the SERP *research*, the keyword *cluster*, and the *links* context
    built upstream. Does NOT use web_search (research already did). Three
    attempts: a parse/contract failure retries with `JSON_RETRY_NUDGE`; a FAQ
    shortfall retries with `FAQS_RETRY_NUDGE` and then soft-degrades to
    `MIN_FAQS`.

    When *required_keywords* is non-empty (caller-provided secondary keywords),
    every phrase is guaranteed to appear in the finished article: a shortfall
    retries with a targeted nudge, and on the final pass any phrase the model
    still omitted is deterministically backfilled into a FAQ so none is ever
    dropped.
    """
    refs = refs or default_refs()
    allowed = links.allowed_urls()
    fallback_cluster = tuple(cluster)

    system = prompts.system_prompt(
        [ctx.country.name], all_categories, keyword=keyword, refs=refs
    )
    rate_lines = filter_rate_lines(ctx, category)
    user = prompts.user_prompt(
        ctx.country.name,
        ctx.country.currency_code,
        ctx.country.de_minimis_usd,
        rate_lines,
        category=category,
        keyword=keyword,
        research=research,
        cluster=cluster,
        links=links,
        refs=refs,
        required_cluster=bool(required_keywords),
    )
    messages = [{"role": "user", "content": f"{system}\n\n{user}"}]

    attempts = 3
    last_err: Exception | None = None
    for attempt in range(attempts):
        is_final = attempt == attempts - 1
        # First pass demands the full 6 FAQs; retry passes soft-degrade.
        min_faqs = 6 if attempt == 0 else prompts.MIN_FAQS
        text = openclaw.chat(cfg, messages)
        try:
            return _to_draft(
                extract_json(text),
                fallback_cluster=fallback_cluster,
                allowed_urls=allowed,
                min_faqs=min_faqs,
                required_keywords=required_keywords,
            )
        except KeywordShortfall as err:
            last_err = err
            if is_final:
                # Model still dropped phrases after its retries — guarantee
                # coverage deterministically by backfilling FAQs.
                return _draft_with_backfilled_keywords(
                    text, err.missing, ctx.country.name,
                    fallback_cluster=fallback_cluster,
                    allowed_urls=allowed,
                )
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": prompts.keywords_retry_nudge(err.missing)})
        except FaqsShortfall as err:
            last_err = err
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": prompts.FAQS_RETRY_NUDGE})
        except ValueError as err:
            last_err = err
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": prompts.JSON_RETRY_NUDGE})

    raise ValueError(
        f"Agent did not return a valid draft for {ctx.country.name} "
        f"after {attempts} attempts: {last_err}"
    )


def _draft_with_backfilled_keywords(
    text: str,
    missing: list[str],
    country: str,
    *,
    fallback_cluster: tuple[str, ...],
    allowed_urls: set[str],
) -> Draft:
    """Parse the final model output and force any missing keywords into FAQs.

    Re-runs `_to_draft` WITHOUT the keyword check (the body/FAQs are otherwise
    valid), then appends one FAQ per still-missing phrase via
    `keywords.backfill_faqs`. Guarantees a provided keyword is never dropped even
    when the model repeatedly refuses to place it.
    """
    draft = _to_draft(
        extract_json(text),
        fallback_cluster=fallback_cluster,
        allowed_urls=allowed_urls,
    )
    faqs = keywords_mod.backfill_faqs(draft.faqs, missing, country)
    return replace(draft, faqs=faqs)
