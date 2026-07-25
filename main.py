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
from app.generation import keywords, links as links_mod, research, writer
from app.generation.references import default_refs
from app.models import Category, Country, KeywordTarget
from app.publish import publish_draft
from app.db import create_admin_client

# Total stages in the per-article trace (see `_stage`).
_TOTAL_STAGES = 7


def _stage(n: int, label: str, mark: str = "✓", detail: str = "") -> None:
    """Print one line of the per-article progress trace.

    `mark` is '…' for an in-progress slow stage, '✓' on success, '✗' on failure.
    Slow stages print twice (… then ✓/✗) so the operator sees activity.
    """
    line = f"  [{n}/{_TOTAL_STAGES}] {label:<13} {mark}"
    if detail:
        line += f" {detail}"
    print(line)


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
        "--secondary-keywords",
        default="",
        metavar="TEXT",
        help="Comma-separated secondary keywords to use instead of auto-generated cluster. "
        'Example: "electronics VAT KE,import tax on electronics in Kenya"',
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
    ``--secondary-keywords`` is a single comma-separated string applied to all targets.
    """
    secondary = tuple(s.strip() for s in args.secondary_keywords.split(",") if s.strip()) if args.secondary_keywords else ()
    targets: list[KeywordTarget] = []
    for i, kw in enumerate(args.keyword):
        country_name = args.country[i] if i < len(args.country) else args.country[-1]
        country = _resolve_country(country_name, countries)
        if country is None:
            print(f"  ! unknown/inactive country: {country_name!r} (keyword {kw!r} skipped)")
            continue
        cat = args.category[i] if i < len(args.category) else None
        targets.append(KeywordTarget(keyword=kw, country=country, category=cat, secondary_keywords=secondary))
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
    """Generate and publish one article for *target*. Returns 1 on error, 0 on success.

    Pipeline (7 stages, traced via `_stage`):
    cluster → links → research → write → cover → publish → mark used.
    """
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

    # Resolve the category name to a UUID for seo_keywords upsert.
    category_id: str | None = None
    for c in categories:
        if c.name == category:
            category_id = c.id
            break

    print(f"→ {target.country.name} ({category}) [{target.keyword}]")
    refs = default_refs()

    # 1. Keyword cluster (custom secondary keywords or auto-generated).
    if target.secondary_keywords:
        cluster = list(target.secondary_keywords)
        _stage(1, "cluster", detail=f"{len(cluster)} custom phrases")
    else:
        cluster = research.build_cluster(target.keyword, target.country, category)
        _stage(1, "cluster", detail=f"{len(cluster)} phrases")

    # 2. Link context (DB internal + allow-listed external).
    link_ctx = links_mod.build_links(db, target.country, category, refs=refs)
    _stage(2, "links", detail=f"{len(link_ctx.internal)} internal, {len(link_ctx.external)} external")

    # 3. SERP research (the web_search agent call — slow).
    _stage(3, "research", mark="…", detail="web_search")
    try:
        serp, used_fallback = research.research_serp(cfg, target.keyword, target.country, category)
    except Exception as err:
        _stage(3, "research", mark="✗", detail=str(err))
        return 1
    fb = " (fallback — search empty)" if used_fallback else ""
    _stage(3, "research", detail=f"{serp.format}, {serp.word_count_target}w, {len(serp.h2_topics)} H2s, {len(serp.paa_questions)} PAA{fb}")

    # 4. Write draft (no web_search — slow).
    _stage(4, "write draft", mark="…", detail="generating")
    try:
        draft = writer.generate_draft(
            cfg, ctx, category_names,
            category=category, keyword=target.keyword,
            research=serp, cluster=cluster, links=link_ctx, refs=refs,
            required_keywords=target.secondary_keywords,
        )
    except Exception as err:
        _stage(4, "write draft", mark="✗", detail=str(err))
        return 1
    words = len(draft.content.split())
    n_int, n_ext = links_mod.count_links(draft.content, link_ctx.allowed_urls())
    faq_note = f"{len(draft.faqs)} faqs"
    if len(draft.faqs) < 6:
        faq_note += " (degraded)"
    kw_note = ""
    if target.secondary_keywords:
        still_missing = keywords.missing_keywords(
            draft.content, draft.tldr, draft.faqs, target.secondary_keywords
        )
        kw_note = (
            f", all {len(target.secondary_keywords)} keywords covered"
            if not still_missing
            else f", {len(still_missing)} keyword(s) MISSING: {', '.join(still_missing)}"
        )
    _stage(4, "write draft", detail=f"{words:,} words, {faq_note}, {n_int} int / {n_ext} ext links{kw_note}")

    # 5. Cover image (Unsplash, hero-only).
    cover = unsplash.fetch_cover(
        cfg,
        draft.image_query,
        "customs inspection cargo",
        "port container terminal",
        "import tax documents",
        "customs clearance port",
    )
    _stage(5, "cover image", mark="✓" if cover else "✗", detail="unsplash hero" if cover else "no cover")

    # 6. Publish (insert draft / dry-run).
    result = publish_draft(
        db, draft, target.country, categories, cover, cfg.post_author,
        dry_run=dry_run,
        publish=publish,
        site_url=cfg.site_url,
        revalidation_token=cfg.revalidation_token,

    )
    pub_mark = "✓" if result.status in ("created",) else "✗"
    pub_detail = f"{result.status}: {result.slug}"
    if result.detail:
        pub_detail += f" — {result.detail}"
    # Report keyword usage: the primary keyword plus the secondary cluster
    # (custom or auto-generated), counting how many actually appear in the body.
    secondary = [c for c in cluster if keywords.normalize(c) != keywords.normalize(target.keyword)]
    p_present, p_total = keywords.count_present(draft.content, draft.tldr, draft.faqs, [target.keyword])
    s_present, s_total = keywords.count_present(draft.content, draft.tldr, draft.faqs, secondary)
    pub_detail += f" | keywords: {p_present}/{p_total} primary, {s_present}/{s_total} secondary"
    _stage(6, "publish", mark=pub_mark, detail=pub_detail)

    # 7. Mark keyword used (store secondary keywords too).
    if target.keyword and result.status == "created":
        db_mod.upsert_keyword(db, target.keyword, target.country.id, category_id=category_id, secondary_keywords=target.secondary_keywords)
        if not dry_run:
            db_mod.mark_keyword_is_used(db, target.keyword)
            _stage(7, "mark used", detail="keyword marked used")
        else:
            _stage(7, "mark used", detail="would mark used (dry-run)")
    else:
        _stage(7, "mark used", mark="·", detail="skipped (not created)")

    if dry_run:
        print(f"    title:    {draft.title}")
        print(f"    category: {draft.category}")
        print(f"    tldr:     {draft.tldr}")
        print(f"    cluster:  {', '.join(draft.keyword_cluster)}")
        print(f"    faqs:     {len(draft.faqs)} — {[f['question'] for f in draft.faqs][:3]}")
        print(f"    links:    {n_int} internal, {n_ext} external (allow-listed)")
        print(f"    body[:200]: {draft.content[:200]!r}")

    return 0 if result.status != "rejected" else 1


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
