"""Domain types used across the SEO bot.

Every dataclass lives here so the data shape has a single source of truth.
Pure types only — no I/O, no business logic, no imports from other app modules.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class Entity:
    """One thing on a scope axis, e.g. Kenya on the ``country`` axis."""

    key: str                       # stable identifier, sent to the site's API
    name: str                      # human name, used in prose
    attrs: Mapping[str, Any] = field(default_factory=dict)  # extra columns (currency, URL, …)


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
class Provider:
    """A row from `providers` — a marketplace the bot can write about.

    The third addressing axis alongside country and category: a post may be
    about AliExpress's shipping fees with no country or category attached. Only
    the fields the prompt and the `blog_posts.provider_id` FK need.
    """

    id: str
    name: str
    base_url: str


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
class ArticleContext:
    """Everything the prompt needs about one article's subject.

    Was `CountryContext` back when every post was country-scoped. All three
    axes are now independently optional, mirroring the nullable
    `blog_posts.country_id` / `category_id` / `provider_id`:

    - country + category  → the classic "duty on electronics in Kenya" post,
      grounded in that country's real `tax_rates` (`rate_lines` is populated).
    - provider only       → "how AliExpress calculates shipping fees", which
      applies everywhere; `rate_lines` is empty and the article is grounded in
      the landed-cost *formula* instead of specific percentages.
    - all three           → "AliExpress electronics duty in Kenya".

    `rate_lines` is empty whenever there is no country, because a percentage is
    only authoritative for one country — a cross-country post that quoted one
    country's rate would be wrong everywhere else.
    """

    country: Country | None
    rate_lines: list[str]        # pre-formatted "Category: X% duty, Y% VAT, ..."
    category_names: list[str]    # categories available for this target
    provider: Provider | None = None
    # Generic scope path for sites that declare their own axes in `Site.axes`
    # (e.g. an origin/destination/visa_type site). Empty on legacy sites.
    entity_scope: tuple[tuple[str, Entity], ...] = ()
    fact_lines: tuple[str, ...] = ()
    scope_options: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class Draft:
    """A validated article draft returned by the agent.

    The first five fields are the original flat contract. `tldr`,
    `keyword_cluster`, and `faqs` are the richer fields added to mirror brief's
    structured output. Collections are tuples so the dataclass stays hashable
    (frozen + mutable defaults don't mix).

    `category` is `""` on a provider-only or all-category post — the model is
    told to omit it when the article isn't about one product category, and
    `publish` maps the empty string to a null `blog_posts.category_id` rather
    than rejecting the draft.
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
    h2_topics: tuple[str, ...]        # competitor H2 union + 1-2 gap-driven topics
    paa_questions: tuple[str, ...]    # mined People-Also-Ask → feed faqs[]
    competitor_gap: str = ""         # what the top-ranking pages miss or skimp on
    pages_read: int = 0              # how many competitor pages were actually opened (0-5)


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
    """One article to write: a keyword plus whichever axes scope it.

    Mirrors a `seo_keywords` row with its FKs resolved. Every axis is optional
    but at least one must be set, so a target is always *about* something:

    - `country` None  → the post applies to every country; no `tax_rates` are
      injected and `country_id` lands null.
    - `category` None → with a country, a category is picked at generation time
      (the old behaviour, so country-scoped runs are unchanged); with a provider
      and no country it stays None and `category_id` lands null.
    - `provider` set  → the post is about that marketplace and is filed under
      `blog_posts.provider_id`.

    `is_valid` is what the CLI and the DB queue both check before spending an
    agent call on a target that couldn't be filed anywhere.
    """

    keyword: str
    country: Country | None = None
    category: str | None = None
    secondary_keywords: tuple[str, ...] = ()  # custom cluster; empty = use build_cluster
    provider: Provider | None = None
    title: str | None = None  # exact editorial title override; None = model-generated
    entity_scope: tuple[tuple[str, Entity], ...] = ()  # generic axes path

    @property
    def is_valid(self) -> bool:
        """True when the target names at least one axis to write about.

        A keyword with no country, no category, and no provider (and no generic
        entity scope) has nothing to ground the article in — the writer would
        have no facts, no formula context, and nowhere to file the result.
        """
        return bool(self.country or self.provider or self.category or self.entity_scope)

    @property
    def is_provider_only(self) -> bool:
        """True for a marketplace post with no country and no category.

        These skip the `tax_rates` grounding entirely and are written against
        the landed-cost formula instead.
        """
        return bool(self.provider) and not self.country and not self.category
