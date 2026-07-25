"""Builds the per-country tax context that grounds each article.

The actual web search happens *inside* the agent turn (the agent calls the
web_search tool). This module's job is the other half of the niche: assembling
the target country's real `tax_rates` into human-readable lines the prompt can
inject, and mapping category UUIDs to names so the model sees "Electronics:
25% duty" instead of opaque ids.
"""

from __future__ import annotations

import random
import re
from typing import Iterable

from ..models import Category, Country, CountryContext, TaxRate

# Collapses any run of whitespace to a single space (for keyword matching).
_WS = re.compile(r"\s+")


def build_context(
    country: Country, categories: list[Category], rates: list[TaxRate]
) -> CountryContext:
    """Assemble grounded tax context for one country.

    Filters `rates` to this country, joins each to its category name, and
    formats one line per category. Only categories with a rate row are offered
    to the model, so it can't pick a category we have no figures for.
    """
    by_id = {c.id: c for c in categories}
    lines: list[str] = []
    names: list[str] = []

    for r in rates:
        if r.country_id != country.id:
            continue
        cat = by_id.get(r.category_id)
        if cat is None:
            continue
        names.append(cat.name)
        lines.append(
            f"- {cat.name}: {r.import_duty_pct:g}% import duty, "
            f"{r.vat_pct:g}% VAT, {r.excise_pct:g}% excise, {r.levy_pct:g}% levy"
        )

    return CountryContext(country=country, rate_lines=lines, category_names=names)


def pick_category(ctx: CountryContext, chosen: str | None = None) -> str:
    """Select the category for one article.

    If *chosen* is given it is validated against the available categories
    (case-insensitive). Otherwise a random category is picked so repeated
    runs distribute across categories instead of always landing on the
    same one.

    Raises ``ValueError`` when *chosen* doesn't match any available category.
    """
    if chosen:
        match = [n for n in ctx.category_names if n.casefold() == chosen.casefold()]
        if not match:
            raise ValueError(
                f"Category {chosen!r} not available for {ctx.country.name}. "
                f"Available: {', '.join(ctx.category_names)}"
            )
        return match[0]
    return random.choice(ctx.category_names)


def filter_rate_lines(ctx: CountryContext, category: str) -> list[str]:
    """Return only the rate line matching *category*."""
    return [l for l in ctx.rate_lines if l.strip().startswith(f"- {category}:")]


# ── Secondary-keyword coverage ───────────────────────────────────────────────
# When the caller *provides* secondary keywords (CLI --secondary-keywords or the
# seo_keywords.secondary_keywords column), every one is a hard requirement: it
# must appear verbatim in the finished article. The writer validates against
# `missing_keywords` (retrying the model with the specifics) and, as a last
# resort, closes any remaining gap deterministically with `backfill_faqs` so a
# provided keyword is never silently dropped.


def normalize(text: str) -> str:
    """Casefold and collapse whitespace, for exact-but-forgiving matching.

    We match keywords case-insensitively and ignore incidental whitespace
    differences (line wraps, double spaces) but nothing else — a phrase counts
    as present only if it appears verbatim otherwise.
    """
    return _WS.sub(" ", text).strip().casefold()


def _article_haystack(content: str, tldr: str, faqs: tuple[dict, ...]) -> str:
    """Normalized concatenation of all reader-visible article text.

    Body *content* + the *tldr* (which ships as the leading "Quick answer"
    block) + every FAQ question/answer — the full surface a reader or search
    engine sees, against which keyword presence is judged.
    """
    faq_text = " ".join(
        f"{f.get('question', '')} {f.get('answer', '')}" for f in faqs
    )
    return normalize(f"{content} {tldr} {faq_text}")


def missing_keywords(
    content: str,
    tldr: str,
    faqs: tuple[dict, ...],
    required: Iterable[str],
) -> list[str]:
    """Return the required phrases absent from the article's full text.

    Presence is judged against the full reader-visible surface (body + tldr +
    FAQs). Order is preserved and duplicates are dropped. An empty *required*
    yields ``[]`` (the no-op path for auto-generated clusters, which stay
    best-effort).
    """
    haystack = _article_haystack(content, tldr, faqs)

    missing: list[str] = []
    seen: set[str] = set()
    for phrase in required:
        norm = normalize(phrase)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        if norm not in haystack:
            missing.append(phrase.strip())
    return missing


def count_present(
    content: str,
    tldr: str,
    faqs: tuple[dict, ...],
    phrases: Iterable[str],
) -> tuple[int, int]:
    """Return ``(present, total)`` for *phrases* across the article text.

    *total* counts the distinct non-empty phrases supplied; *present* counts how
    many of them appear verbatim (case-insensitive) in the reader-visible text.
    Used to report primary/secondary keyword usage on the console regardless of
    whether the cluster was caller-provided or auto-generated.
    """
    haystack = _article_haystack(content, tldr, faqs)

    present = 0
    total = 0
    seen: set[str] = set()
    for phrase in phrases:
        norm = normalize(phrase)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        total += 1
        if norm in haystack:
            present += 1
    return present, total


def backfill_faqs(
    faqs: tuple[dict, ...],
    missing: Iterable[str],
    country: str,
) -> tuple[dict, ...]:
    """Append one natural FAQ per still-missing phrase so none is ever dropped.

    The deterministic last resort after the model has had its retries. Each new
    FAQ's question is the exact phrase turned into a question (so the phrase
    appears verbatim), with a short answer grounded in the target *country* —
    one FAQ per phrase, appended after the existing ones. Phrases already covered
    add nothing.
    """
    additions: list[dict] = []
    for phrase in missing:
        phrase = phrase.strip()
        if not phrase:
            continue
        question = phrase[0].upper() + phrase[1:]
        if not question.endswith("?"):
            question += "?"
        answer = (
            f"Yes. Commercial imports into {country} are assessed for import "
            f"tax, so budget for duty, VAT and any levies on the customs value. "
            f"Use the DutyPricing calculator to get the exact figure for your order."
        )
        additions.append({"question": question, "answer": answer})
    return faqs + tuple(additions)
