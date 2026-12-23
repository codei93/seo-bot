"""Service-role Supabase client factory + read-only data access.

Used by exactly one thing: the DutyPricing exporter (`app/export_data.py`),
which snapshots the live niche (countries, categories, providers, tax_rates and
published posts) into `uploads/dutypricing/data.json`. The bot's normal run never
touches Supabase — it reads that file and publishes through the site's API — so
the service-role key is only needed on the machine that refreshes the export.

Domain shapes match `client/supabase/migrations/20260504083419_initial_schema.sql`.
"""

from __future__ import annotations

import httpx
from supabase import Client, ClientOptions, create_client

from config import Config
from .models import Category, Country, Provider, TaxRate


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


def get_published_posts(db: Client, limit: int = 500) -> list[dict]:
    """Return published posts (newest first) as raw rows for internal linking.

    Only the columns the exporter needs: the slug and title for the link, the
    publish time for ordering, and the three scope foreign keys so each post can
    be matched to the country/provider a new article is about.
    """
    res = (
        db.table("blog_posts")
        .select("slug, title, published_at, country_id, category_id, provider_id")
        .eq("is_published", True)
        .order("published_at", desc=True)
        .limit(limit)
        .execute()
    )
    return list(res.data or [])
