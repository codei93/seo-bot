"""Refresh a site's `data.json` from its source of truth.

    python -m app.export_data --site dutypricing

DutyPricing keeps its niche in Supabase, so this snapshots the active countries,
categories and providers, every tax rate (as a quotable fact) and the published
posts (for internal links) into `sites/dutypricing/data.json` — the one format
the bot reads for every site. Run it whenever rates change or new posts go live;
the bot warns when the file is more than 30 days old.

This is the only place the bot touches Supabase, and so the only place the
service-role key is needed. A site whose data.json is maintained by hand has no
`data_source` in its site.json and no exporter.

`build_dutypricing_data` is pure (rows in, dict out) so it is tested offline.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from slugify import slugify

from config import Config
from .facts import SCHEMA_VERSION
from .models import Category, Country, Provider, TaxRate
from .sites import Site, SiteError, resolve_site

_SOURCE_LABEL = "DutyPricing database (tax_rates)"


def provider_key(name: str) -> str:
    """Stable key for a provider: its slugified name (``AliExpress`` -> ``aliexpress``)."""
    return slugify(name)


def rate_text(rate: TaxRate) -> str:
    """The quotable rate line, e.g. ``25% import duty, 16% VAT, 0% excise, 0% levy``."""
    return (
        f"{rate.import_duty_pct:g}% import duty, {rate.vat_pct:g}% VAT, "
        f"{rate.excise_pct:g}% excise, {rate.levy_pct:g}% levy"
    )


def _attrs(**values: object) -> dict:
    """Drop None values so the JSON only carries what a row actually has."""
    return {k: v for k, v in values.items() if v is not None}


def build_dutypricing_data(
    site: Site,
    countries: list[Country],
    categories: list[Category],
    providers: list[Provider],
    rates: list[TaxRate],
    posts: list[dict],
    *,
    now: datetime | None = None,
) -> dict:
    """Turn DutyPricing's rows into the uniform data.json structure.

    Database UUIDs never leave this function: every entity gets a readable key
    (country = lowercase ISO code, category = slug, provider = slugified name)
    and facts/posts refer to those keys, which is also what the bot sends to the
    site's API as `scope`.
    """
    stamp = (now or datetime.now(timezone.utc)).replace(microsecond=0)

    country_key = {c.id: c.code.strip().lower() for c in countries}
    category_key = {c.id: c.slug for c in categories}
    provider_key_by_id = {p.id: provider_key(p.name) for p in providers}
    category_name = {c.id: c.name for c in categories}

    axes = {
        "country": [
            {
                "key": country_key[c.id],
                "name": c.name,
                "attrs": _attrs(
                    code=c.code,
                    currency_code=c.currency_code,
                    de_minimis_usd=c.de_minimis_usd,
                    description=c.description,
                    meta_description=c.meta_description,
                    how_duties_calculated=c.how_duties_calculated,
                    example_calculation=c.example_calculation,
                ),
            }
            for c in countries
        ],
        "category": [{"key": category_key[c.id], "name": c.name} for c in categories],
        "provider": [
            {
                "key": provider_key_by_id[p.id],
                "name": p.name,
                "attrs": _attrs(url=p.base_url or None),
            }
            for p in providers
        ],
    }

    facts = []
    for r in rates:
        # Rates for inactive countries/categories aren't exported (off-niche).
        if r.country_id not in country_key or r.category_id not in category_key:
            continue
        facts.append(
            {
                "scope": {
                    "country": country_key[r.country_id],
                    "category": category_key[r.category_id],
                },
                "label": category_name[r.category_id],
                "text": rate_text(r),
                "source": _SOURCE_LABEL,
                "updated": stamp.date().isoformat(),
            }
        )
    facts.sort(key=lambda f: (f["scope"]["country"], f["scope"]["category"]))

    exported_posts = []
    seen_slugs: set[str] = set()
    for row in posts:
        slug = (row.get("slug") or "").strip()
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        scope = {}
        if row.get("country_id") in country_key:
            scope["country"] = country_key[row["country_id"]]
        if row.get("category_id") in category_key:
            scope["category"] = category_key[row["category_id"]]
        if row.get("provider_id") in provider_key_by_id:
            scope["provider"] = provider_key_by_id[row["provider_id"]]
        exported_posts.append(
            {
                "slug": slug,
                "title": (row.get("title") or slug).strip(),
                "url": site.post_url(slug),
                "scope": scope,
                "published_at": row.get("published_at") or "",
            }
        )

    return {
        "schema": SCHEMA_VERSION,
        "site": site.id,
        "generated_at": stamp.isoformat(),
        "axes": axes,
        "facts": facts,
        "posts": exported_posts,
    }


def _export_dutypricing(site: Site, cfg: Config) -> dict:
    """Read DutyPricing's Supabase tables and build its data.json."""
    from . import db as db_mod  # imported here so tests need no Supabase client

    client = db_mod.create_admin_client(cfg)
    return build_dutypricing_data(
        site,
        db_mod.get_countries(client),
        db_mod.get_categories(client),
        db_mod.get_providers(client),
        db_mod.get_tax_rates(client),
        db_mod.get_published_posts(client),
    )


# Exporters by `data_source` name in site.json.
EXPORTERS: dict[str, Callable[[Site, Config], dict]] = {
    "dutypricing-supabase": _export_dutypricing,
}


def write_data(path: Path, data: dict) -> None:
    """Write *data* as pretty JSON, atomically so a failed run never half-writes it."""
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh a site's data.json from its source.")
    parser.add_argument("--site", help="Site id (defaults to the only configured site).")
    args = parser.parse_args(argv)

    try:
        site = resolve_site(args.site)
        exporter = EXPORTERS.get(site.data_source)
        if exporter is None:
            print(
                f"Site {site.id!r} has no exporter (data_source={site.data_source!r}); "
                f"its data.json is maintained by hand at {site.data_path}."
            )
            return 1
        data = exporter(site, Config.load())
    except (SiteError, RuntimeError) as err:
        print(f"Error: {err}")
        return 1

    write_data(site.data_path, data)
    print(
        f"Wrote {site.data_path}: "
        f"{len(data['axes']['country'])} countries, "
        f"{len(data['axes']['category'])} categories, "
        f"{len(data['axes']['provider'])} providers, "
        f"{len(data['facts'])} facts, {len(data['posts'])} posts."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
