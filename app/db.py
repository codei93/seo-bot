"""Service-role Supabase client factory + data access.

Reads the live niche (countries, categories, tax_rates) that grounds every
article, resolves the UUID foreign keys `blog_posts` needs, checks slug
uniqueness, and inserts draft posts. All reads/writes go through the
service-role client so RLS never hides a row from the bot.

Domain shapes match `client/supabase/migrations/20260504083419_initial_schema.sql`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
from supabase import Client, ClientOptions, create_client

from config import Config
from .models import Category, Country, KeywordTarget, TaxRate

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


def get_unused_keyword(db: Client) -> KeywordTarget | None:
    """Fetch the oldest unused keyword with its resolved country.

    Returns None when every keyword has been used.
    """
    res = (
        db.table("seo_keywords")
        .select("keyword, country_id, category_id, secondary_keywords")
        .eq("is_used", False)
        .order("created_at")
        .limit(1)
        .execute()
    )
    if not res.data:
        return None

    row = res.data[0]
    country = _resolve_country_by_id(db, row["country_id"])
    if country is None:
        return None

    category = None
    if row.get("category_id"):
        category = _resolve_category_name_by_id(db, row["category_id"])

    secondary = tuple(row.get("secondary_keywords") or [])
    return KeywordTarget(keyword=row["keyword"], country=country, category=category, secondary_keywords=secondary)


def mark_keyword_is_used(db: Client, keyword: str) -> None:
    """Set is_used = true and record the timestamp."""
    (
        db.table("seo_keywords")
        .update({"is_used": True, "used_at": "now()"})
        .eq("keyword", keyword)
        .execute()
    )


def upsert_keyword(db: Client, keyword: str, country_id: str, category_id: str | None = None, secondary_keywords: tuple[str, ...] | None = None) -> None:
    """Insert a keyword row, or update country/category if it already exists."""
    payload = {"keyword": keyword, "country_id": country_id}
    if category_id:
        payload["category_id"] = category_id
    if secondary_keywords:
        payload["secondary_keywords"] = list(secondary_keywords)
    (
        db.table("seo_keywords")
        .upsert(payload, on_conflict="keyword")
        .execute()
    )
