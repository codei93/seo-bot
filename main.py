"""DutyBridge SEO bot — entry point.

Per run: read the live niche (countries × categories × tax_rates) from Supabase,
then for each selected country run the OpenClaw agent (DeepSeek V4 Flash via
opencode) to write a tax-import article grounded in that country's real rates,
fetch an Unsplash cover, and insert it as a draft (is_published = false) for
review.

Usage:
    python main.py                      # POSTS_PER_RUN countries
    python main.py --limit 1            # just one
    python main.py --country Kenya      # a specific country (repeatable)
    python main.py --dry-run            # generate + print, never write the DB
"""

from __future__ import annotations

import argparse
import sys

from config import Config
from app import db as db_mod
from app.clients import unsplash
from app.generation import keywords, writer
from app.publish import publish_draft
from app.db import create_admin_client


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Define the CLI surface (see module docstring for examples)."""
    p = argparse.ArgumentParser(description="Generate DutyBridge blog drafts.")
    p.add_argument(
        "--country",
        action="append",
        default=[],
        metavar="NAME",
        help="Target a specific country by name (repeatable). Default: all active.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max posts to generate this run. Default: POSTS_PER_RUN from .env.",
    )
    p.add_argument(
        "--category",
        action="append",
        default=[],
        metavar="NAME",
        help="Force a specific product category (repeatable, aligned to countries). "
        "Default: random pick each run.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and print drafts without writing to the database.",
    )
    return p.parse_args(argv)


def _select_countries(
    all_countries: list[data.Country], wanted: list[str], limit: int
) -> list[data.Country]:
    """Pick which countries to write for this run.

    Explicit `--country` names are matched case-insensitively (unknown names are
    warned about). Otherwise take the first `limit` active countries.
    """
    if wanted:
        by_name = {c.name.casefold(): c for c in all_countries}
        chosen: list[data.Country] = []
        for name in wanted:
            country = by_name.get(name.casefold())
            if country is None:
                print(f"  ! unknown/inactive country: {name!r} (skipped)")
                continue
            chosen.append(country)
        return chosen
    return all_countries[:limit]


def main(argv: list[str]) -> int:
    """Run the bot. Returns a process exit code (0 = no errors)."""
    args = _parse_args(argv)
    cfg = Config.load()
    limit = args.limit if args.limit is not None else cfg.posts_per_run

    db = create_admin_client(cfg)

    # One read each — the niche is small enough to pull whole and filter locally.
    countries = db_mod.get_countries(db)
    categories = db_mod.get_categories(db)
    rates = db_mod.get_tax_rates(db)
    category_names = [c.name for c in categories]

    targets = _select_countries(countries, args.country, limit)
    if not targets:
        print("No countries selected — nothing to do.")
        return 0

    mode = "DRY RUN" if args.dry_run else "LIVE"
    print(f"[{mode}] generating drafts for: {', '.join(c.name for c in targets)}\n")

    errors = 0
    for i, country in enumerate(targets):
        ctx = keywords.build_context(country, categories, rates)
        if not ctx.rate_lines:
            print(f"  ! no tax_rates on file — skipping (nothing to ground content in)")
            continue

        # Pick category: CLI override at matching index, else random.
        cat_arg = args.category[i] if i < len(args.category) else None
        try:
            category = keywords.pick_category(ctx, cat_arg)
        except ValueError as err:
            errors += 1
            print(f"→ {country.name}")
            print(f"  ✗ {err}")
            continue

        print(f"→ {country.name} ({category})")

        try:
            draft = writer.generate_draft(cfg, ctx, category_names, category=category)
        except Exception as err:  # agent/network/parse failure for this country
            errors += 1
            print(f"  ✗ generation failed: {err}")
            continue

        # Try the model's query first, then broader fallbacks — a narrow query
        # like "electronics" can return zero Unsplash results on its own.
        cover = unsplash.fetch_cover(
            cfg,
            draft.image_query,
            f"{draft.category} {country.name} import",
            f"{draft.category} goods",
            "shipping logistics",
            "cargo port",
        )
        result = publish_draft(
            db, draft, country, categories, cover, cfg.post_author,
            dry_run=args.dry_run,
            site_url=cfg.site_url,
            revalidation_token=cfg.revalidation_token,
        )

        cover_note = "with cover" if cover else "no cover"
        print(f"  {result.status}: {result.slug} ({cover_note})")
        if result.detail:
            print(f"    {result.detail}")
        if args.dry_run:
            # Show enough to eyeball niche + grounding without a DB round-trip.
            print(f"    title: {draft.title}")
            print(f"    category: {draft.category}")
            print(f"    body[:200]: {draft.content[:200]!r}")

    print(f"\nDone. {errors} error(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
