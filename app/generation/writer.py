"""Runs the blog-writing agent and parses its richer JSON draft.

Wraps prompt assembly (`prompts`), the model call (`llm`), and the fragile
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
from ..clients import llm
from ..models import ArticleContext, Draft, LinkContext, ResearchResult
from . import keywords as keywords_mod
from . import links as links_mod
from . import prompts
from .keywords import filter_rate_lines
from ..sites import Site
from .references import Refs, refs_for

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
    category_required: bool = True,
) -> Draft:
    """Validate the parsed object against the contract and coerce to a Draft.

    Raises ValueError on a missing/empty *hard* field (title, meta, content,
    image_query, and `category` when *category_required*). `tldr` is derived if
    absent; `keyword_cluster` falls back to `fallback_cluster`. FAQs are coerced
    and, if fewer than `min_faqs` valid entries remain, a `FaqsShortfall` is
    raised so the caller can nudge for more before soft-degrading. When
    `allowed_urls` is given, links in the body whose URL isn't allowed are
    stripped. When `required_keywords` is given, any phrase absent from the
    body+tldr+FAQs raises `KeywordShortfall` so the caller can nudge (and, as a
    last resort, backfill it into a FAQ).

    *category_required* is False on an all-category post (provider-only, or a
    country post with no category): the prompt asks for `""` there, so an empty
    category is the contract being met, not a violation. The draft keeps the
    empty string and `publish` maps it to a null `category_id`.
    """
    hard = ["title", "meta_description", "content", "image_query"]
    if category_required:
        hard.append("category")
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
        # "" on an all-category post; `publish` maps it to a null category_id.
        category=str(obj.get("category", "")).strip(),
        image_query=str(obj["image_query"]).strip(),
        tldr=tldr,
        keyword_cluster=cluster,
        faqs=faqs,
    )


def generate_draft(
    cfg: Config,
    ctx: ArticleContext,
    all_categories: list[str],
    *,
    site: Site,
    category: str | None,
    keyword: str,
    research: ResearchResult,
    cluster: list[str],
    links: LinkContext,
    refs: Refs | None = None,
    required_keywords: tuple[str, ...] = (),
    all_countries: tuple[str, ...] = (),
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

    *ctx* may carry no country (a provider-only or all-country post) and
    *category* may be None. In that case the allowed-country list handed to the
    system prompt is *all_countries* rather than the single target, so the model
    knows the market it is writing for without singling one out.
    """
    refs = refs or refs_for(site)
    allowed = links.allowed_urls()
    fallback_cluster = tuple(cluster)

    country_scoped = ctx.country is not None
    category_scoped = bool(category)
    provider_name = ctx.provider.name if ctx.provider else ""

    # A country-scoped post pins the model to its one country; a cross-country
    # post gets the full allowed list so it can address them as a group.
    scoped_countries = (
        [ctx.country.name] if ctx.country else list(all_countries)
    )

    system = prompts.system_prompt(
        scoped_countries,
        all_categories,
        keyword=keyword,
        refs=refs,
        site=site,
        provider=provider_name,
        country_scoped=country_scoped,
        category_scoped=category_scoped,
    )
    rate_lines = filter_rate_lines(ctx, category)
    user = prompts.user_prompt(
        ctx.country.name if ctx.country else "",
        ctx.country.currency_code if ctx.country else "",
        ctx.country.de_minimis_usd if ctx.country else 0.0,
        rate_lines,
        category=category or "",
        keyword=keyword,
        research=research,
        cluster=cluster,
        links=links,
        refs=refs,
        site=site,
        required_cluster=bool(required_keywords),
        provider=provider_name,
        provider_url=ctx.provider.base_url if ctx.provider else "",
        all_countries=all_countries,
    )
    messages = [{"role": "user", "content": f"{system}\n\n{user}"}]

    attempts = 3
    last_err: Exception | None = None
    for attempt in range(attempts):
        is_final = attempt == attempts - 1
        # First pass demands the full 6 FAQs; retry passes soft-degrade.
        min_faqs = 6 if attempt == 0 else prompts.MIN_FAQS
        text = llm.chat(cfg, messages, stage="write")
        try:
            return _to_draft(
                extract_json(text),
                fallback_cluster=fallback_cluster,
                allowed_urls=allowed,
                min_faqs=min_faqs,
                required_keywords=required_keywords,
                category_required=category_scoped,
            )
        except KeywordShortfall as err:
            last_err = err
            if is_final:
                # Model still dropped phrases after its retries — guarantee
                # coverage deterministically by backfilling FAQs.
                return _draft_with_backfilled_keywords(
                    text, err.missing,
                    ctx.country.name if ctx.country else None,
                    cta=site.cta,
                    fallback_cluster=fallback_cluster,
                    allowed_urls=allowed,
                    category_required=category_scoped,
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
        f"Agent did not return a valid draft for {keywords_mod.subject(ctx)} "
        f"after {attempts} attempts: {last_err}"
    )


def _draft_with_backfilled_keywords(
    text: str,
    missing: list[str],
    country: str | None,
    *,
    cta: str,
    fallback_cluster: tuple[str, ...],
    allowed_urls: set[str],
    category_required: bool = True,
) -> Draft:
    """Parse the final model output and force any missing keywords into FAQs.

    Re-runs `_to_draft` WITHOUT the keyword check (the body/FAQs are otherwise
    valid), then appends one FAQ per still-missing phrase via
    `keywords.backfill_faqs`. Guarantees a provided keyword is never dropped even
    when the model repeatedly refuses to place it.

    *country* is None on a provider-only post, which `backfill_faqs` phrases for
    any destination rather than naming a country the post never scoped to.
    """
    draft = _to_draft(
        extract_json(text),
        fallback_cluster=fallback_cluster,
        allowed_urls=allowed_urls,
        category_required=category_required,
    )
    faqs = keywords_mod.backfill_faqs(draft.faqs, missing, country, cta)
    return replace(draft, faqs=faqs)
