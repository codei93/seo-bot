"""SEO blog bot — entry point.

Writes SEO blog drafts for a site and sends them to that site's API endpoint.
Each site is a row in the bot's own database (profile, facts location,
reference locations — see `app/store.py`, `app/sites.py` and `app/facts.py`);
pick one with ``--site`` (optional while only one exists). Needs ``DATABASE_URL``
set (see `.env.example`).

Give it a keyword and what the post is about:

    python main.py --keyword "Kenya electronics duties 2026" --country KE
    python main.py --keyword "Kenya electronics duties 2026" --country KE --category electronics
    python main.py --keyword "Does AliExpress charge import duty" --provider AliExpress
    python main.py --keyword "AliExpress duties in Kenya" --provider AliExpress --country KE
    python main.py --site dutypricing --keyword "..." --country KE --dry-run

A post is scoped by up to three independent axes of the site's data:

- ``--country`` (+ optional ``--category``) — the classic post, grounded in that
  country's real rates from the site's facts file.
- ``--provider`` alone — a marketplace post that applies to every market. No
  percentages are quoted; it's grounded in the site's reference facts instead.
- both — a marketplace post narrowed to one country, with that country's rates.

Posts arrive as drafts by default, and the site's endpoint saves them
unpublished for review. Pass ``--publish`` to send ``is_published: true`` and
publish every generated post immediately on a site that supports it.
``--dry-run`` runs everything except the final request.

**Before any generation work starts for a keyword**, the bot checks the site's
keyword ledger (the ``keywords`` table, see `app/ledger.py`): if the keyword or
any of its secondary keywords was already used on this site — as a primary OR a
secondary keyword of a past post — the target is rejected with no cluster, no
research, no model call, and nothing sent. A keyword is recorded as used only
once the site confirms the post was saved, so a rejected, failed, or dry-run
attempt never blocks a later retry.
"""

from __future__ import annotations

import argparse
import sys

from config import Config
from app import store
from app.clients import llm, unsplash
from app.facts import DataError, SiteData, load_data
from app.generation import keywords, links as links_mod, research, writer
from app.ledger import KeywordLedger, LedgerError, load_ledger
from app.generation.references import refs_for
from app.models import Category, Country, Entity, KeywordTarget, Provider
from app.publish import publish_draft, publish_scope_draft
from app.sites import AxisSpec, Site, SiteError, resolve_site

# Total stages in the per-article trace (see `_stage`).
_TOTAL_STAGES = 6


def _stage(n: int, label: str, mark: str = "✓", detail: str = "") -> None:
    """Print one line of the per-article progress trace.

    `mark` is '…' for an in-progress slow stage, '✓' on success, '✗' on failure.
    Slow stages print twice (… then ✓/✗) so the operator sees activity.
    """
    line = f"  [{n}/{_TOTAL_STAGES}] {label:<13} {mark}"
    if detail:
        line += f" {detail}"
    print(line)


def _common_parser() -> argparse.ArgumentParser:
    """Arguments shared by every site profile (before site axes are known)."""
    p = argparse.ArgumentParser(description="Generate blog drafts and send them to a site.")
    p.add_argument(
        "--site",
        default=None,
        metavar="ID",
        help="Site to write for (a row in the sites table). "
        "Optional while only one site is configured.",
    )
    p.add_argument(
        "--keyword",
        action="append",
        default=[],
        metavar="TEXT",
        help="Blog topic (repeatable, needs scope axes for the site).",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max posts to generate this run. Default: POSTS_PER_RUN from .env.",
    )
    p.add_argument(
        "--secondary-keywords",
        default="",
        metavar="TEXT",
        help="Comma-separated secondary keywords to use instead of auto-generated cluster. "
        'Example: "electronics VAT KE,import tax on electronics in Kenya"',
    )
    p.add_argument(
        "--title",
        action="append",
        default=[],
        metavar="TEXT",
        help="Exact editorial title to use instead of an LLM-generated one. "
        "Optional; repeatable and aligned by position with --keyword. Keywords "
        "without a supplied title use an LLM-generated title. The title must "
        "contain the primary keyword verbatim and differ from the keyword itself.",
    )
    p.add_argument(
        "--publish",
        action="store_true",
        help="Submit generated posts as published instead of drafts. Applies to "
        "every post in the run; omitted means drafts.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and print posts without sending anything to the site.",
    )
    return p


def _legacy_parser() -> argparse.ArgumentParser:
    p = _common_parser()
    p.add_argument(
        "--country",
        action="append",
        default=[],
        metavar="CODE|NAME",
        help="Target a country by code or name (e.g. KE, Kenya). "
        "(repeatable, aligned to keywords). Omit it with --provider for a post "
        "that applies to every market.",
    )
    p.add_argument(
        "--category",
        action="append",
        default=[],
        metavar="SLUG|NAME",
        help="Force a specific category by slug or name (e.g. electronics, Electronics). "
        "(repeatable, aligned to keywords). "
        "Default: random pick per country, or none for a provider-only post.",
    )
    p.add_argument(
        "--provider",
        action="append",
        default=[],
        metavar="NAME",
        help="Write about a marketplace by name (e.g. AliExpress). "
        "(repeatable, aligned to keywords). Pair with --keyword. May be used "
        "instead of --country for a post that applies to every market, or "
        "alongside it to narrow the post to one country.",
    )
    return p


def _scope_parser(axes: tuple[AxisSpec, ...]) -> argparse.ArgumentParser:
    p = _common_parser()
    for spec in axes:
        p.add_argument(
            f"--{spec.flag}",
            dest=f"scope_{spec.key}",
            action="append",
            default=[],
            metavar="KEY|NAME",
            help=spec.help or f"{spec.label} (entity key or name; repeatable, aligned to keywords).",
        )
    return p


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Define the legacy CLI surface (see module docstring for examples)."""
    return _legacy_parser().parse_args(argv)


def _resolve_country(identifier: str, all_countries: list[Country]) -> Country | None:
    """Match a country by code or name (case-insensitive, code preferred)."""
    by_code = {c.code.casefold(): c for c in all_countries}
    by_name = {c.name.casefold(): c for c in all_countries}
    return by_code.get(identifier.casefold()) or by_name.get(identifier.casefold())


def _resolve_provider(identifier: str, all_providers: list[Provider]) -> Provider | None:
    """Match a provider by name (case-insensitive)."""
    by_name = {p.name.casefold(): p for p in all_providers}
    return by_name.get(identifier.casefold())


def _build_cli_targets(
    args: argparse.Namespace, countries: list[Country], providers: list[Provider]
) -> list[KeywordTarget]:
    """Build KeywordTarget list from CLI --keyword / --country / --provider triples.

    Each of ``--country``, ``--category``, and ``--provider`` is optional per
    position, but a keyword needs at least one of country or provider or it has
    no subject. Positional lists shorter than ``--keyword`` reuse their last
    entry for country and provider (so one ``--provider AliExpress`` applies to
    every keyword in the run), while ``--category`` pads with None — an absent
    category means "pick one" or "no category", not "reuse the previous".

    ``--secondary-keywords`` is a single comma-separated string applied to all targets.
    ``--title`` is positionally aligned without reuse: a keyword past the last
    supplied title uses the model-generated title.
    """
    secondary = tuple(s.strip() for s in args.secondary_keywords.split(",") if s.strip()) if args.secondary_keywords else ()
    targets: list[KeywordTarget] = []
    for i, kw in enumerate(args.keyword):
        country = None
        if args.country:
            country_name = args.country[i] if i < len(args.country) else args.country[-1]
            country = _resolve_country(country_name, countries)
            if country is None:
                print(f"  ! unknown/inactive country: {country_name!r} (keyword {kw!r} skipped)")
                continue

        provider = None
        if args.provider:
            provider_name = args.provider[i] if i < len(args.provider) else args.provider[-1]
            provider = _resolve_provider(provider_name, providers)
            if provider is None:
                print(f"  ! unknown/inactive provider: {provider_name!r} (keyword {kw!r} skipped)")
                continue

        cat = args.category[i] if i < len(args.category) else None
        title = args.title[i].strip() if i < len(args.title) else None
        target = KeywordTarget(
            keyword=kw, country=country, category=cat,
            secondary_keywords=secondary, provider=provider, title=title,
        )
        if not target.is_valid:
            print(f"  ! keyword {kw!r} has no country, provider, or category — skipped")
            continue
        targets.append(target)
    return targets


def _build_scope_targets(
    args: argparse.Namespace, site: Site, data: SiteData
) -> list[KeywordTarget]:
    """Build KeywordTarget list for a site that declares its own axes."""
    secondary = (
        tuple(s.strip() for s in args.secondary_keywords.split(",") if s.strip())
        if args.secondary_keywords
        else ()
    )
    targets: list[KeywordTarget] = []
    for i, kw in enumerate(args.keyword):
        scope: list[tuple[str, Entity]] = []
        skipped = False
        for spec in site.axes:
            values = getattr(args, f"scope_{spec.key}", [])
            if not values:
                continue
            raw = values[i] if i < len(values) else values[-1]
            entity = data.find(spec.key, raw)
            if entity is None:
                print(
                    f"  ! unknown {spec.label.lower()}: {raw!r} "
                    f"(keyword {kw!r} skipped)"
                )
                skipped = True
                break
            scope.append((spec.key, entity))
        if skipped:
            continue
        title = args.title[i].strip() if i < len(args.title) else None
        target = KeywordTarget(
            keyword=kw,
            secondary_keywords=secondary,
            title=title,
            entity_scope=tuple(scope),
        )
        if not target.is_valid:
            flags = " / ".join(f"--{spec.flag}" for spec in site.axes)
            print(f"  ! keyword {kw!r} has no scope value ({flags}) — skipped")
            continue
        targets.append(target)
    return targets


def _generate_for_scope_target(
    cfg: Config,
    site: Site,
    data: SiteData,
    ledger: KeywordLedger,
    target: KeywordTarget,
    dry_run: bool,
    published: bool = False,
) -> int:
    """Generate and send one article for a custom-axis *target*."""
    try:
        conflicts = ledger.conflicts(target.keyword, target.secondary_keywords)
    except LedgerError as err:
        print(f"→ {target.keyword!r} — ERROR checking the keyword ledger: {err}")
        return 1
    if conflicts:
        print(f"→ {target.keyword!r} — REJECTED, not generating")
        for c in conflicts:
            print(f"  ✗ {c}")
        return 1

    ctx = keywords.build_scope_context(site, data, target.entity_scope)
    scope_label = " · ".join(entity.name for _, entity in target.entity_scope)
    if not ctx.fact_lines:
        print(
            f"  ! no facts on file in {site.id}/data.json for {scope_label} — skipping"
        )
        return 1

    print(f"→ {scope_label} [{target.keyword}]")
    refs = refs_for(site)

    if target.secondary_keywords:
        cluster = list(target.secondary_keywords)
        _stage(1, "cluster", detail=f"{len(cluster)} custom phrases")
    else:
        cluster = research.build_cluster(
            target.keyword,
            None,
            None,
            site=site,
            entity_scope=target.entity_scope,
        )
        _stage(1, "cluster", detail=f"{len(cluster)} phrases")

    link_ctx = links_mod.build_scope_links(
        site, data, target.entity_scope, refs=refs
    )
    _stage(2, "links", detail=f"{len(link_ctx.internal)} internal, {len(link_ctx.external)} external")

    _stage(3, "research", mark="…", detail="web_search")
    try:
        serp, used_fallback = research.research_scope_serp(
            cfg, target.keyword, target.entity_scope, site
        )
    except Exception as err:
        _stage(3, "research", mark="✗", detail=str(err))
        return 1
    fb = " (fallback — search empty)" if used_fallback else ""
    pages = f"{serp.pages_read} competitor page(s) read" if not used_fallback else "no pages read"
    _stage(3, "research", detail=f"{serp.format}, {serp.word_count_target}w, {len(serp.h2_topics)} H2s, {len(serp.paa_questions)} PAA, {pages}{fb}")

    _stage(4, "write draft", mark="…", detail="generating")
    try:
        draft, quality_issues = writer.generate_draft(
            cfg, ctx, [],
            site=site, category=None, keyword=target.keyword,
            research=serp, cluster=cluster, links=link_ctx, refs=refs,
            required_keywords=target.secondary_keywords,
            forced_title=target.title,
        )
    except Exception as err:
        _stage(4, "write draft", mark="✗", detail=str(err))
        return 1
    words = len(draft.content.split())
    n_int, n_ext = links_mod.count_links(draft.content, link_ctx.allowed_urls(), site.base_url)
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
    quality_note = f", {len(quality_issues)} quality issue(s) remain" if quality_issues else ", quality checks clean"
    _stage(4, "write draft", detail=f"{words:,} words, {faq_note}, {n_int} int / {n_ext} ext links{kw_note}{quality_note}")
    for issue in quality_issues:
        print(f"    ! {issue}")

    cover = unsplash.fetch_cover(cfg, draft.image_query, *site.image_fallbacks)
    _stage(5, "cover image", mark="✓" if cover else "✗", detail="unsplash hero" if cover else "no cover")

    scope = {axis: entity.key for axis, entity in target.entity_scope}
    result = publish_scope_draft(
        site, draft, scope, cover,
        keyword=target.keyword,
        secondary_keywords=target.secondary_keywords,
        dry_run=dry_run,
        published=published,
    )
    if result.status == "created":
        pub_mark = "✓"
    elif result.status == "skipped-duplicate":
        pub_mark = "·"
    else:
        pub_mark = "✗"
    pub_detail = f"{result.status}: {result.slug}"
    if result.detail:
        pub_detail += f" — {result.detail}"
    if result.url:
        pub_detail += f" → {result.url}"
    if result.status == "created" and not dry_run:
        try:
            ledger.record(target.keyword, target.secondary_keywords, result.url)
        except LedgerError as err:
            print(f"  ! PUBLISHED but failed to record in the keyword ledger: {err}")
    secondary = [c for c in cluster if keywords.normalize(c) != keywords.normalize(target.keyword)]
    p_present, p_total = keywords.count_present(draft.content, draft.tldr, draft.faqs, [target.keyword])
    s_present, s_total = keywords.count_present(draft.content, draft.tldr, draft.faqs, secondary)
    pub_detail += f" | keywords: {p_present}/{p_total} primary, {s_present}/{s_total} secondary"
    _stage(6, "publish", mark=pub_mark, detail=pub_detail)

    if dry_run:
        print(f"    status:   {'published' if published else 'draft'}")
        print(f"    title:    {draft.title}")
        print(f"    scope:    {scope_label}")
        print(f"    category: {draft.category or '(none)'}")
        print(f"    tldr:     {draft.tldr}")
        print(f"    cluster:  {', '.join(draft.keyword_cluster)}")
        print(f"    faqs:     {len(draft.faqs)} — {[f['question'] for f in draft.faqs][:3]}")
        print(f"    links:    {n_int} internal, {n_ext} external (allow-listed)")
        print(f"    body[:200]: {draft.content[:200]!r}")

    return 0 if result.status in ("created", "skipped-duplicate") else 1


def _generate_for_target(
    cfg: Config,
    site: Site,
    data: SiteData,
    ledger: KeywordLedger,
    target: KeywordTarget,
    categories: list[Category],
    category_names: list[str],
    dry_run: bool,
    all_country_names: tuple[str, ...] = (),
    published: bool = False,
) -> int:
    """Generate and send one article for *target*. Returns 1 on error, 0 on success.

    The keyword-ledger check runs FIRST, before anything else: no cluster, no
    links, no model call, nothing sent, if the keyword or any secondary keyword
    was already used on this site. Only once past that does the pipeline run
    (6 stages, traced via `_stage`): cluster → links → research → write → cover
    → publish.

    *target* may name any combination of country, category, and provider.
    *all_country_names* is the full country list, handed to the writer so a post
    with no target country still knows which markets it addresses.
    *published* is forwarded to `publish_draft` (False sends a draft).
    """
    try:
        conflicts = ledger.conflicts(target.keyword, target.secondary_keywords)
    except LedgerError as err:
        print(f"→ {target.keyword!r} — ERROR checking the keyword ledger: {err}")
        return 1
    if conflicts:
        print(f"→ {target.keyword!r} — REJECTED, not generating")
        for c in conflicts:
            print(f"  ✗ {c}")
        return 1

    ctx = keywords.build_context(target.country, categories, data, provider=target.provider)
    # Rates are only required for a country-scoped post: that's the case whose
    # whole value is quoting real percentages. A provider-only or all-country post
    # is grounded in the landed-cost formula instead, so an empty rate set is
    # expected rather than a failure.
    if target.country is not None and not ctx.rate_lines:
        print(f"  ! no rates on file in {site.id}/data.json for {target.country.name} — skipping")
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
        print(f"→ {keywords.subject(ctx)}")
        print(f"  ✗ {err}")
        return 1

    # Header names every axis in play so the trace is readable for all shapes,
    # e.g. "→ AliExpress · Kenya (Electronics) [keyword]" or "→ AliExpress [keyword]".
    scope = " · ".join(
        part for part in (
            target.provider.name if target.provider else "",
            target.country.name if target.country else "all countries",
        ) if part
    )
    cat_tag = f" ({category})" if category else " (all categories)"
    print(f"→ {scope}{cat_tag} [{target.keyword}]")
    refs = refs_for(site)

    # 1. Keyword cluster (custom secondary keywords or auto-generated).
    if target.secondary_keywords:
        cluster = list(target.secondary_keywords)
        _stage(1, "cluster", detail=f"{len(cluster)} custom phrases")
    else:
        cluster = research.build_cluster(
            target.keyword, target.country, category, provider=target.provider, vocab=site.vocab
        )
        _stage(1, "cluster", detail=f"{len(cluster)} phrases")

    # 2. Link context (site pages + related posts + allow-listed external).
    link_ctx = links_mod.build_links(
        site, data, target.country, category, refs=refs, provider=target.provider
    )
    _stage(2, "links", detail=f"{len(link_ctx.internal)} internal, {len(link_ctx.external)} external")

    # 3. SERP research (the web_search agent call — slow).
    _stage(3, "research", mark="…", detail="web_search")
    try:
        serp, used_fallback = research.research_serp(
            cfg, target.keyword, target.country, category, provider=target.provider, vocab=site.vocab
        )
    except Exception as err:
        _stage(3, "research", mark="✗", detail=str(err))
        return 1
    fb = " (fallback — search empty)" if used_fallback else ""
    pages = f"{serp.pages_read} competitor page(s) read" if not used_fallback else "no pages read"
    _stage(3, "research", detail=f"{serp.format}, {serp.word_count_target}w, {len(serp.h2_topics)} H2s, {len(serp.paa_questions)} PAA, {pages}{fb}")

    # 4. Write draft (no web_search — slow).
    _stage(4, "write draft", mark="…", detail="generating")
    try:
        draft, quality_issues = writer.generate_draft(
            cfg, ctx, category_names,
            site=site, category=category, keyword=target.keyword,
            research=serp, cluster=cluster, links=link_ctx, refs=refs,
            required_keywords=target.secondary_keywords,
            all_countries=all_country_names,
            forced_title=target.title,
        )
    except Exception as err:
        _stage(4, "write draft", mark="✗", detail=str(err))
        return 1
    words = len(draft.content.split())
    n_int, n_ext = links_mod.count_links(draft.content, link_ctx.allowed_urls(), site.base_url)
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
    quality_note = f", {len(quality_issues)} quality issue(s) remain" if quality_issues else ", quality checks clean"
    _stage(4, "write draft", detail=f"{words:,} words, {faq_note}, {n_int} int / {n_ext} ext links{kw_note}{quality_note}")
    for issue in quality_issues:
        print(f"    ! {issue}")

    # 5. Cover image (Unsplash, hero-only).
    cover = unsplash.fetch_cover(cfg, draft.image_query, *site.image_fallbacks)
    _stage(5, "cover image", mark="✓" if cover else "✗", detail="unsplash hero" if cover else "no cover")

    # 6. Publish (send the draft to the site's API / dry-run).
    result = publish_draft(
        site, draft, target.country, categories, cover,
        keyword=target.keyword,
        secondary_keywords=target.secondary_keywords,
        dry_run=dry_run,
        provider=target.provider,
        # The model was asked for an empty category when the post isn't
        # category-scoped, so don't run the off-niche category filter on it.
        category_expected=bool(category),
        published=published,
    )
    if result.status == "created":
        pub_mark = "✓"
    elif result.status == "skipped-duplicate":
        pub_mark = "·"
    else:
        pub_mark = "✗"
    pub_detail = f"{result.status}: {result.slug}"
    if result.detail:
        pub_detail += f" — {result.detail}"
    if result.url:
        pub_detail += f" → {result.url}"
    if result.status == "created" and not dry_run:
        try:
            ledger.record(target.keyword, target.secondary_keywords, result.url)
        except LedgerError as err:
            # The post is already live on the site; failing to record it as used
            # is a real problem (a retry could duplicate it) but not one that
            # should crash the rest of the batch — surface it loudly instead.
            print(f"  ! PUBLISHED but failed to record in the keyword ledger: {err}")
    # Report keyword usage: the primary keyword plus the secondary cluster
    # (custom or auto-generated), counting how many actually appear in the body.
    secondary = [c for c in cluster if keywords.normalize(c) != keywords.normalize(target.keyword)]
    p_present, p_total = keywords.count_present(draft.content, draft.tldr, draft.faqs, [target.keyword])
    s_present, s_total = keywords.count_present(draft.content, draft.tldr, draft.faqs, secondary)
    pub_detail += f" | keywords: {p_present}/{p_total} primary, {s_present}/{s_total} secondary"
    _stage(6, "publish", mark=pub_mark, detail=pub_detail)

    if dry_run:
        print(f"    status:   {'published' if published else 'draft'}")
        print(f"    title:    {draft.title}")
        print(f"    scope:    {scope}{cat_tag}")
        print(f"    category: {draft.category or '(none)'}")
        print(f"    tldr:     {draft.tldr}")
        print(f"    cluster:  {', '.join(draft.keyword_cluster)}")
        print(f"    faqs:     {len(draft.faqs)} — {[f['question'] for f in draft.faqs][:3]}")
        print(f"    links:    {n_int} internal, {n_ext} external (allow-listed)")
        print(f"    body[:200]: {draft.content[:200]!r}")

    return 0 if result.status in ("created", "skipped-duplicate") else 1


def main(argv: list[str]) -> int:
    """Run the bot. Returns a process exit code (0 = no errors)."""
    base_args, _ = _common_parser().parse_known_args(argv)
    cfg = Config.load()
    llm.reset_usage()

    if not base_args.keyword:
        print(
            "Error: give at least one --keyword, with the site's scope flags "
            "(see --help)."
        )
        return 1

    # Reject placeholder or empty keyword values.
    for kw in base_args.keyword:
        stripped = kw.strip()
        if not stripped or stripped == "...":
            print(
                "Error: --keyword value must be a real topic, "
                f"got {kw!r}."
            )
            return 1

    if len(base_args.title) > len(base_args.keyword):
        print(
            f"Error: {len(base_args.title)} --title value(s) were given for "
            f"{len(base_args.keyword)} --keyword value(s); provide at most one title "
            "per keyword."
        )
        return 1

    for kw, title in zip(base_args.keyword, base_args.title):
        title = title.strip()
        problem = keywords.title_keyword_problem(title, kw)
        if problem:
            print(f"Error: invalid --title for {kw!r}: {problem}")
            return 1

    try:
        cfg.require("db_url")
        engine = store.make_engine(cfg.db_url)
        store.ensure_schema(engine)
        site = resolve_site(engine, base_args.site)
        data = load_data(site)
    except (RuntimeError, SiteError, DataError) as err:
        print(f"Error: {err}")
        return 1

    generic = bool(site.axes)
    if generic:
        args = _scope_parser(site.axes).parse_args(argv)
    else:
        args = _parse_args(argv)
        # A scope flag needs a keyword to attach to. --keyword itself needs at
        # least one scope: a country (the classic post) or a provider (a
        # marketplace post that spans countries). --category alone is not enough.
        scoped = bool(args.country or args.provider)
        if scoped and not args.keyword:
            print("Error: --country / --provider must be used with --keyword.")
            return 1
        if args.keyword and not scoped:
            print(
                "Error: --keyword needs --country and/or --provider so the article "
                "has a subject."
            )
            return 1

    if not args.dry_run:
        problem = site.api_problem()
        if problem:
            print(f"Error: {problem}")
            return 1

    warning = data.stale_warning()
    if warning:
        print(f"  ! {warning}")

    countries = data.countries()
    categories = data.categories()
    providers = data.providers()
    category_names = [c.name for c in categories]
    # Handed to the writer so a post with no target country can still name the
    # markets the site covers instead of inventing a scope.
    all_country_names = tuple(c.name for c in countries)

    ledger = load_ledger(engine, site.id)

    targets = (
        _build_scope_targets(args, site, data)
        if generic
        else _build_cli_targets(args, countries, providers)
    )
    if not targets:
        print("No valid keywords to generate. Exiting.")
        return 1

    # Apply --limit if provided.
    limit = args.limit if args.limit is not None else cfg.posts_per_run
    targets = targets[:limit]

    mode = "DRY RUN" if args.dry_run else "LIVE"
    delivery = "published" if args.publish else "draft"
    kw_tag = ", ".join(t.keyword for t in targets)
    print(f"[{mode}] {site.id} — generating ({delivery}): {kw_tag}\n")

    errors = 0
    for target in targets:
        if generic:
            err = _generate_for_scope_target(
                cfg, site, data, ledger, target, args.dry_run,
                published=args.publish,
            )
        else:
            err = _generate_for_target(
                cfg, site, data, ledger, target, categories, category_names, args.dry_run,
                all_country_names=all_country_names,
                published=args.publish,
            )
        errors += err

    print(f"\nDone. {errors} error(s).")
    usage = llm.usage_summary()
    if usage:
        print(usage)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
