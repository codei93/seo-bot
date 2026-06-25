"""Builds the per-country tax context that grounds each article.

The actual web search happens *inside* the agent turn (the agent calls the
web_search tool). This module's job is the other half of the niche: assembling
the target country's real `tax_rates` into human-readable lines the prompt can
inject, and mapping category UUIDs to names so the model sees "Electronics:
25% duty" instead of opaque ids.
"""

from __future__ import annotations

import random

from ..models import Category, Country, CountryContext, TaxRate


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
