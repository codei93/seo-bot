"""DutyBridge SEO bot — entry point.

Reads the live niche (countries × categories × tax_rates) from Supabase, then
generates blog drafts. Two modes:

**CLI mode** — ``--keyword`` + ``--country`` (both required together):
    python main.py --keyword "Kenya electronics duties 2026" --country KE
    python main.py --keyword "Kenya electronics duties 2026" --country KE --category electronics

**DB mode** — no ``--keyword`` / ``--country``:
    python main.py                      # pulls next unused keyword from seo_keywords
    python main.py --dry-run            # same, but never writes the DB

Usage:
    python main.py --keyword "Kenya electronics duties 2026" --country KE
    python main.py --keyword "Kenya electronics duties 2026" --country KE --category electronics
    python main.py                      # pull next unused keyword from seo_keywords
    python main.py --dry-run            # dry-run in either mode
    python main.py --keyword "Kenya electronics duties 2026" --country KE --publish
    python main.py --keyword "Nigeria electronics duties 2026" --country Nigeria --category Electronics
"""

from __future__ import annotations

import argparse
import sys

from config import Config
from app import db as db_mod
from app.clients import unsplash
from app.generation import keywords, writer
from app.models import Category, Country, KeywordTarget
from app.publish import publish_draft
from app.db import create_admin_client


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Define the CLI surface (see module docstring for examples)."""
    p = argparse.ArgumentParser(description="Generate DutyBridge blog drafts.")
    p.add_argument(
        "--keyword",
        action="append",
        default=[],
        metavar="TEXT",
        help="Blog topic (repeatable, pairs with --country). "
        "Omit both --keyword and --country to pull the next unused keyword from the DB.",
    )
    p.add_argument(
        "--country",
        action="append",
        default=[],
        metavar="CODE|NAME",
        help="Target a country by code or name (e.g. KE, Kenya). "
        "(repeatable, pairs with --keyword). "
        "Omit both --keyword and --country to pull the next unused keyword from the DB.",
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
        metavar="SLUG|NAME",
        help="Force a specific category by slug or name (e.g. electronics, Electronics). "
        "(repeatable, aligned to keywords). "
        "Default: random pick each run.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and print drafts without writing to the database.",
    )
    p.add_argument(
        "--publish",
        action="store_true",
        help="Publish immediately instead of saving as draft.",
    )
    return p.parse_args(argv)


def _resolve_country(identifier: str, all_countries: list[Country]) -> Country | None:
    """Match a country by code or name (case-insensitive, code preferred)."""
    by_code = {c.code.casefold(): c for c in all_countries}
    by_name = {c.name.casefold(): c for c in all_countries}
    return by_code.get(identifier.casefold()) or by_name.get(identifier.casefold())


def _build_cli_targets(
    args: argparse.Namespace, countries: list[Country]
) -> list[KeywordTarget]:
    """Build KeywordTarget list from CLI --keyword / --country pairs.

    ``--category`` is optional per position; missing entries get None.
    """
    targets: list[KeywordTarget] = []
    for i, kw in enumerate(args.keyword):
        country_name = args.country[i] if i < len(args.country) else args.country[-1]
        country = _resolve_country(country_name, countries)
        if country is None:
            print(f"  ! unknown/inactive country: {country_name!r} (keyword {kw!r} skipped)")
            continue
        cat = args.category[i] if i < len(args.category) else None
        targets.append(KeywordTarget(keyword=kw, country=country, category=cat))
    return targets


def _build_db_target(db) -> list[KeywordTarget]:
    """Pull the next unused keyword from seo_keywords and wrap it as a target.

    Returns an empty list when every keyword has been used.
    """
    target = db_mod.get_unused_keyword(db)
    return [target] if target else []


def _generate_for_target(
    cfg: Config,
    db,
    target: KeywordTarget,
    categories: list[Category],
    rates: list,
    category_names: list[str],
    dry_run: bool,
    publish: bool = False,
) -> int:
    """Generate and publish one article for *target*. Returns 1 on error, 0 on success."""
    ctx = keywords.build_context(target.country, categories, rates)
    if not ctx.rate_lines:
        print(f"  ! no tax_rates on file for {target.country.name} — skipping")
        return 1

    cat_arg = target.category
    if cat_arg:
        for c in categories:
            if c.slug.casefold() == cat_arg.casefold():
                cat_arg = c.name
                break
    try:
        category = keywords.pick_category(ctx, cat_arg)
    except ValueError as err:
        print(f"→ {target.country.name}")
        print(f"  ✗ {err}")
        return 1

    print(f"→ {target.country.name} ({category}) [{target.keyword}]")

    try:
        draft = writer.generate_draft(
            cfg, ctx, category_names, category=category, keyword=target.keyword
        )
    except Exception as err:
        print(f"  ✗ generation failed: {err}")
        return 1

    cover = unsplash.fetch_cover(
        cfg,
        draft.image_query,
        "customs inspection cargo",
        "port container terminal",
        "import tax documents",
        "customs clearance port",
    )

    result = publish_draft(
        db, draft, target.country, categories, cover, cfg.post_author,
        dry_run=dry_run,
        publish=publish,
        site_url=cfg.site_url,
        revalidation_token=cfg.revalidation_token,
    )

    cover_note = "with cover" if cover else "no cover"
    print(f"  {result.status}: {result.slug} ({cover_note})")
    if result.detail:
        print(f"    {result.detail}")

    if target.keyword and result.status == "created":
        db_mod.upsert_keyword(db, target.keyword, target.country.id)
        if not dry_run:
            db_mod.mark_keyword_is_used(db, target.keyword)
            print(f"    keyword marked used")
        else:
            print(f"    keyword would be marked used (dry-run)")

    if dry_run:
        print(f"    title: {draft.title}")
        print(f"    category: {draft.category}")
        print(f"    body[:200]: {draft.content[:200]!r}")

    return 0


def main(argv: list[str]) -> int:
    """Run the bot. Returns a process exit code (0 = no errors)."""
    args = _parse_args(argv)
    cfg = Config.load()

    # Validate: --keyword and --country must be both given or both omitted.
    if bool(args.keyword) != bool(args.country):
        print(
            "Error: --keyword and --country must be used together "
            "(both given or both omitted)."
        )
        return 1

    # Reject placeholder or empty keyword values.
    for kw in args.keyword:
        stripped = kw.strip()
        if not stripped or stripped == "...":
            print(
                "Error: --keyword value must be a real topic, "
                f"got {kw!r}."
            )
            return 1

    db = create_admin_client(cfg)

    countries = db_mod.get_countries(db)
    categories = db_mod.get_categories(db)
    rates = db_mod.get_tax_rates(db)
    category_names = [c.name for c in categories]

    # Build the list of targets.
    if args.keyword:
        targets = _build_cli_targets(args, countries)
    else:
        targets = _build_db_target(db)

    if not targets:
        print("No keywords supplied and no unused keywords in DB. Exiting.")
        return 1

    # Apply --limit if provided.
    limit = args.limit if args.limit is not None else cfg.posts_per_run
    targets = targets[:limit]

    mode = "DRY RUN" if args.dry_run else "LIVE"
    kw_tag = ", ".join(t.keyword for t in targets)
    print(f"[{mode}] generating: {kw_tag}\n")

    errors = 0
    for target in targets:
        err = _generate_for_target(
            cfg, db, target, categories, rates, category_names, args.dry_run,
            publish=args.publish,
        )
        errors += err

    print(f"\nDone. {errors} error(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
