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
    """A validated article draft returned by the agent.

    The first five fields are the original flat contract. `tldr`,
    `keyword_cluster`, and `faqs` are the richer fields added to mirror brief's
    structured output. Collections are tuples so the dataclass stays hashable
    (frozen + mutable defaults don't mix).
    """

    title: str
    meta_description: str
    content: str
    category: str
    image_query: str
    tldr: str = ""
    keyword_cluster: tuple[str, ...] = ()
    faqs: tuple[dict, ...] = ()  # ({"question": ..., "answer": ...}, ...)


@dataclass(frozen=True)
class ResearchResult:
    """Structured output of the SERP-research phase (`research.research_serp`).

    Small by design — a weak model parses a tight contract far more reliably
    than one big nested object — and every field degrades to a deterministic
    fallback so a flaky search never hard-fails the run.
    """

    format: str                      # guide | list | tutorial | comparison | news
    word_count_target: int           # clamped to [900, 1800]
    h2_topics: tuple[str, ...]        # SERP H2 union + 1-2 gap topics
    paa_questions: tuple[str, ...]    # mined People-Also-Ask → feed faqs[]


@dataclass(frozen=True)
class Link:
    """One link the writer may use, with a suggested anchor.

    Internal links are built from real DB rows; external links come from the
    curated `references/sources.md` allow-list. Either way the URL is known-good
    before it reaches the model, and `links.validate_links` strips anything the
    model emits that isn't on the supplied set.
    """

    url: str
    suggested_anchor: str
    external: bool = False


@dataclass(frozen=True)
class LinkContext:
    """The internal + external links handed to one article's write call."""

    internal: tuple[Link, ...] = ()
    external: tuple[Link, ...] = ()

    def allowed_urls(self) -> set[str]:
        """Every URL the writer is permitted to link to (for validation)."""
        return {l.url for l in self.internal} | {l.url for l in self.external}


@dataclass(frozen=True)
class KeywordTarget:
    """An unused keyword row from seo_keywords with its resolved country."""

    keyword: str
    country: Country
    category: str | None  # None means "pick randomly at generation time"
    secondary_keywords: tuple[str, ...] = ()  # custom cluster; empty = use build_cluster
