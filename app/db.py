"""Service-role Supabase client factory + data access.

Reads the live niche (countries, categories, tax_rates) that grounds every
article, resolves the UUID foreign keys `blog_posts` needs, checks slug
uniqueness, and inserts draft posts. All reads/writes go through the
service-role client so RLS never hides a row from the bot.

Domain shapes match `client/supabase/migrations/20260504083419_initial_schema.sql`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from supabase import Client, create_client

from config import Config
from .models import Category, Country, TaxRate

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
    return create_client(cfg.supabase_url, cfg.supabase_service_key)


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
