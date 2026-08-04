"""Service-role Supabase client factory + data access.

Reads the live niche (countries, categories, providers, tax_rates) that grounds
every article, resolves the UUID foreign keys `blog_posts` needs, checks slug
uniqueness, and inserts draft posts. All reads/writes go through the
service-role client so RLS never hides a row from the bot.

`blog_posts.country_id` / `category_id` / `provider_id` are all nullable, so
every resolver here returns `None` rather than raising on a missing axis — a
provider-only post legitimately has no country.

Domain shapes match `client/supabase/migrations/20260504083419_initial_schema.sql`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
from supabase import Client, ClientOptions, create_client

from config import Config
from .models import Category, Country, KeywordTarget, Provider, TaxRate

if TYPE_CHECKING:
    pass


# ── Client factory ────────────────────────────────────────────────────────


def create_admin_client(cfg: Config) -> Client:
    """Build a service-role Supabase client.

    The service-role key is a full-access credential — this client must only
    ever run server-side in the bot, never be shipped anywhere browser-facing.
    Raises early with a clear message if the URL or key is missing.
    """
    cfg.require("supabase_url", "supabase_service_key")
    # Force HTTP/1.1: Supabase's edge sends a graceful HTTP/2 GOAWAY after the
    # first response, which httpx then trips over when it reuses the pooled
    # (already-terminated) connection for the next query — RemoteProtocolError on
    # the 2nd `.execute()` of a run. HTTP/1.1 reopens connections transparently.
    return create_client(
        cfg.supabase_url,
        cfg.supabase_service_key,
        options=ClientOptions(
            httpx_client=httpx.Client(http2=False, timeout=120),
        ),
    )


# ── Reads ──────────────────────────────────────────────────────────────────


def get_countries(db: Client) -> list[Country]:
    """Return active countries — the country axis of the bot's niche.

    Only `is_active = true` rows: inactive countries aren't shown on the site,
    so writing blog content for them would be off-niche.
    """
    res = (
        db.table("countries")
        .select("id, name, code, currency_code, de_minimis_usd, is_active, description, meta_description, how_duties_calculated, example_calculation")
        .eq("is_active", True)
        .order("name")
        .execute()
    )
    return [
        Country(
            id=r["id"],
            name=r["name"],
            code=r["code"],
            currency_code=r["currency_code"],
            de_minimis_usd=float(r.get("de_minimis_usd") or 0),
            description=r.get("description"),
            meta_description=r.get("meta_description"),
            how_duties_calculated=r.get("how_duties_calculated"),
            example_calculation=r.get("example_calculation"),
        )
        for r in res.data
    ]


def get_categories(db: Client) -> list[Category]:
    """Return active product categories — the topic axis of the niche."""
    res = (
        db.table("categories")
        .select("id, name, slug, is_active")
        .eq("is_active", True)
        .order("name")
        .execute()
    )
    return [Category(id=r["id"], name=r["name"], slug=r["slug"]) for r in res.data]


def get_providers(db: Client) -> list[Provider]:
    """Return active providers — the marketplace axis of the niche.

    Same `is_active` filter as countries and categories: an inactive provider
    isn't linked anywhere on the site, so writing about it would be off-niche.
    """
    res = (
        db.table("providers")
        .select("id, name, base_url, is_active")
        .eq("is_active", True)
        .order("name")
        .execute()
    )
    return [
        Provider(id=r["id"], name=r["name"], base_url=r["base_url"]) for r in res.data
    ]


def get_tax_rates(db: Client) -> list[TaxRate]:
    """Return every tax_rate row.

    These are the real numbers the article must quote verbatim. Returned flat;
    callers filter by `country_id` to build a single country's context.
    """
    res = (
        db.table("tax_rates")
        .select(
            "country_id, category_id, import_duty_pct, vat_pct, excise_pct, levy_pct"
        )
        .execute()
    )
    return [
        TaxRate(
            country_id=r["country_id"],
            category_id=r["category_id"],
            import_duty_pct=float(r.get("import_duty_pct") or 0),
            vat_pct=float(r.get("vat_pct") or 0),
            excise_pct=float(r.get("excise_pct") or 0),
            levy_pct=float(r.get("levy_pct") or 0),
        )
        for r in res.data
    ]


# ── Writes ─────────────────────────────────────────────────────────────────


def slug_exists(db: Client, slug: str) -> bool:
    """Return True if a `blog_posts` row already uses this slug.

    `slug` is UNIQUE in the schema, so inserting a duplicate would raise. We
    check first to skip cleanly (and idempotently) instead of erroring on
    re-runs over the same topic.
    """
    res = db.table("blog_posts").select("id").eq("slug", slug).limit(1).execute()
    return bool(res.data)


def insert_draft(db: Client, row: dict) -> dict:
    """Insert one draft post and return the created row.

    Caller is responsible for forcing `is_published = false` /
    `published_at = None` (see `publish.py`) — this function just writes what
    it's given. Returns the inserted row (including the generated `id`).
    """
    res = db.table("blog_posts").insert(row).execute()
    if not res.data:
        raise RuntimeError(f"Insert returned no row for slug={row.get('slug')!r}")
    return res.data[0]


# ── Keywords ────────────────────────────────────────────────────────────────


def _resolve_country_by_id(db: Client, country_id: str) -> Country | None:
    """Fetch a single country by UUID, return None if not found/not active."""
    res = (
        db.table("countries")
        .select("id, name, code, currency_code, de_minimis_usd, description, meta_description, how_duties_calculated, example_calculation")
        .eq("id", country_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    if not res.data:
        return None
    r = res.data[0]
    return Country(
        id=r["id"],
        name=r["name"],
        code=r["code"],
        currency_code=r["currency_code"],
        de_minimis_usd=float(r.get("de_minimis_usd") or 0),
        description=r.get("description"),
        meta_description=r.get("meta_description"),
        how_duties_calculated=r.get("how_duties_calculated"),
        example_calculation=r.get("example_calculation"),
    )


def _resolve_category_name_by_id(db: Client, category_id: str) -> str | None:
    """Fetch a category's name by UUID, return None if not found."""
    res = (
        db.table("categories")
        .select("name")
        .eq("id", category_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    return res.data[0]["name"] if res.data else None


def _resolve_provider_by_id(db: Client, provider_id: str) -> Provider | None:
    """Fetch a single provider by UUID, return None if not found/not active."""
    res = (
        db.table("providers")
        .select("id, name, base_url")
        .eq("id", provider_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    if not res.data:
        return None
    r = res.data[0]
    return Provider(id=r["id"], name=r["name"], base_url=r["base_url"])


def get_unused_keyword(db: Client) -> KeywordTarget | None:
    """Fetch the oldest unused keyword with its FKs resolved.

    All three axes are nullable in `seo_keywords`, so each is resolved only when
    present: a provider-only row yields a target with `country` None, which the
    pipeline writes against the landed-cost formula instead of specific rates.

    Returns None when every keyword has been used, and skips (returns None for)
    a row whose axes all failed to resolve — an inactive provider or country
    leaves nothing to write about.
    """
    res = (
        db.table("seo_keywords")
        .select("keyword, country_id, category_id, provider_id, secondary_keywords")
        .eq("is_used", False)
        .order("created_at")
        .limit(1)
        .execute()
    )
    if not res.data:
        return None

    row = res.data[0]

    # Each FK is optional; a row may name any one, two, or all three axes.
    country = _resolve_country_by_id(db, row["country_id"]) if row.get("country_id") else None
    provider = _resolve_provider_by_id(db, row["provider_id"]) if row.get("provider_id") else None
    category = _resolve_category_name_by_id(db, row["category_id"]) if row.get("category_id") else None

    secondary = tuple(row.get("secondary_keywords") or [])
    target = KeywordTarget(
        keyword=row["keyword"],
        country=country,
        category=category,
        secondary_keywords=secondary,
        provider=provider,
    )
    # A row whose every FK is null or resolved to an inactive row has no
    # subject — treat it as unusable rather than writing an unscoped article.
    return target if target.is_valid else None


def mark_keyword_is_used(db: Client, keyword: str) -> None:
    """Set is_used = true and record the timestamp."""
    (
        db.table("seo_keywords")
        .update({"is_used": True, "used_at": "now()"})
        .eq("keyword", keyword)
        .execute()
    )


def upsert_keyword(
    db: Client,
    keyword: str,
    country_id: str | None = None,
    category_id: str | None = None,
    secondary_keywords: tuple[str, ...] | None = None,
    provider_id: str | None = None,
) -> None:
    """Insert a keyword row, or update its axes if it already exists.

    Every axis is optional, matching the nullable FKs — a provider-only keyword
    passes `provider_id` alone. Only non-null axes are written so an upsert over
    an existing row never clobbers a set axis with a null.
    """
    payload: dict = {"keyword": keyword}
    if country_id:
        payload["country_id"] = country_id
    if category_id:
        payload["category_id"] = category_id
    if provider_id:
        payload["provider_id"] = provider_id
    if secondary_keywords:
        payload["secondary_keywords"] = list(secondary_keywords)
    (
        db.table("seo_keywords")
        .upsert(payload, on_conflict="keyword")
        .execute()
    )
