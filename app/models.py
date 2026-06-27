"""Domain types used across the SEO bot.

Every dataclass lives here so the data shape has a single source of truth.
Pure types only — no I/O, no business logic, no imports from other app modules.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Country:
    """A row from `countries` (only the fields the bot uses)."""

    id: str
    name: str
    code: str
    currency_code: str
    de_minimis_usd: float
    description: str | None = None
    meta_description: str | None = None
    how_duties_calculated: str | None = None
    example_calculation: str | None = None


@dataclass(frozen=True)
class Category:
    """A row from `categories`."""

    id: str
    name: str
    slug: str


@dataclass(frozen=True)
class TaxRate:
    """A row from `tax_rates`, the authoritative duty/VAT/excise/levy figures."""

    country_id: str
    category_id: str
    import_duty_pct: float
    vat_pct: float
    excise_pct: float
    levy_pct: float


@dataclass(frozen=True)
class CountryContext:
    """Everything the prompt needs about one target country."""

    country: Country
    rate_lines: list[str]        # pre-formatted "Category: X% duty, Y% VAT, ..."
    category_names: list[str]    # categories this country actually has rates for


@dataclass(frozen=True)
class Draft:
    """A validated article draft returned by the agent."""

    title: str
    meta_description: str
    content: str
    category: str
    image_query: str


@dataclass(frozen=True)
class KeywordTarget:
    """An unused keyword row from seo_keywords with its resolved country."""

    keyword: str
    country: Country
    category: str | None  # None means "pick randomly at generation time"
