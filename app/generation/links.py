"""Internal + external link building and validation.

brief requires 3–5 internal links and 2–3 external authoritative links per post.
seo-bot has no in-repo routes — the client app renders posts from the DB — so we
can't link to files. Instead we build links *deterministically* from data the bot
already holds (the resolved country) or can query (`blog_posts`), plus a curated
external allow-list (`references/sources.md`). The exact URLs are handed to the
writer; `validate_links` then strips anything the model emits that isn't on the
supplied set, so a hallucinated slug can never ship a 404.

Site URL conventions (confirmed): base `https://dutypricing.com/en`, blog index
`/blog`, single post `/blog/{slug}`, country page `/{country-code}`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..models import Country, Link, LinkContext, Provider
from .references import Refs, default_refs

if TYPE_CHECKING:
    from supabase import Client

# Canonical site root (the /en tree is canonical; no [lang] variant).
_BASE = "https://dutypricing.com/en"

# Minimums the writer should hit (soft — surfaced, not hard-enforced).
MIN_INTERNAL = 3
MIN_EXTERNAL = 2


def _country_segment(country: Country) -> str:
    """The URL segment for a country page.

    The client routes country pages at `/{code}` (lowercased ISO code, e.g.
    `/ke`). Pinned to `code` rather than a name-slug as the confirmed convention.
    """
    return (country.code or country.name).strip().lower()


def build_internal_links(
    db: "Client | None",
    country: Country | None,
    *,
    current_slug: str = "",
    provider: Provider | None = None,
) -> list[Link]:
    """Build the internal-link set: home, blog index, country page, related posts.

    Always yields at least two (home + blog index), plus the country page when
    the post targets a country. A provider-only post has no `/{code}` page to
    link to — the client routes country pages, not provider pages — so the
    3-internal minimum is instead met by related posts, and the anchors lean on
    the calculator rather than a country name.

    Related posts are a best-effort query — any DB error degrades to the statics.
    """
    links: list[Link] = [
        Link(url=_BASE, suggested_anchor="DutyPricing import duty calculator"),
        Link(url=f"{_BASE}/blog", suggested_anchor="import duty guides"),
    ]
    if country is not None:
        links.append(
            Link(
                url=f"{_BASE}/{_country_segment(country)}",
                suggested_anchor=f"{country.name} import duty calculator",
            )
        )
    links += _related_posts(db, country, current_slug, provider)
    return links


def _related_posts(
    db: "Client | None",
    country: Country | None,
    current_slug: str,
    provider: Provider | None = None,
) -> list[Link]:
    """Up to 3 recent published posts on the same axis (best-effort).

    Filters by country when the post has one, else by provider — so a
    provider-only post still gets real related links (other posts about the same
    marketplace) rather than falling back to just home + blog index. With neither
    axis the query is skipped: an unfiltered "recent posts" list isn't *related*
    to anything, and a weak model given irrelevant anchors links them badly.
    """
    if db is None:
        return []
    try:
        query = (
            db.table("blog_posts")
            .select("slug, title")
            .eq("is_published", True)
        )
        if country is not None:
            query = query.eq("country_id", country.id)
        elif provider is not None:
            query = query.eq("provider_id", provider.id)
        else:
            return []
        res = (
            query
            .order("published_at", desc=True)
            .limit(4)  # fetch one extra in case the current slug is in the set
            .execute()
        )
    except Exception:
        return []

    out: list[Link] = []
    for row in res.data or []:
        slug = (row.get("slug") or "").strip()
        if not slug or slug == current_slug:
            continue
        title = (row.get("title") or slug).strip()
        out.append(Link(url=f"{_BASE}/blog/{slug}", suggested_anchor=title))
        if len(out) >= 3:
            break
    return out


def build_links(
    db: "Client | None",
    country: Country | None,
    category: str | None,
    *,
    current_slug: str = "",
    refs: Refs | None = None,
    provider: Provider | None = None,
) -> LinkContext:
    """Assemble the full internal + external link context for one article.

    With no country, `pick_sources` gets empty name/code and returns the `##
    Global` allow-list entries (WCO, WTO and the like) — the right authorities to
    cite for a cross-border post that isn't about one jurisdiction.
    """
    refs = refs or default_refs()
    internal = build_internal_links(
        db, country, current_slug=current_slug, provider=provider
    )
    external = refs.pick_sources(
        country.name if country else "", country.code if country else "", limit=3
    )
    return LinkContext(internal=tuple(internal), external=tuple(external))


# ── Validation ───────────────────────────────────────────────────────────────

_MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^\s)]+)\)")


def validate_links(content: str, allowed: set[str]) -> tuple[str, int]:
    """Strip any markdown link whose URL isn't in `allowed`.

    A stripped link is replaced by its anchor text (the prose stays readable,
    the bad href is gone). Returns ``(cleaned_content, stripped_count)`` so the
    caller can report how many hallucinated links were removed.
    """
    stripped = 0

    def _sub(m: re.Match) -> str:
        nonlocal stripped
        anchor, url = m.group(1), m.group(2)
        if url in allowed:
            return m.group(0)
        stripped += 1
        return anchor or url

    cleaned = _MD_LINK.sub(_sub, content)
    return cleaned, stripped


def count_links(content: str, allowed: set[str]) -> tuple[int, int]:
    """Count (internal-or-allowed, external) links present in `content`.

    Used for the soft-target check + progress trace. 'External' here means an
    allowed URL that is not under the site base.
    """
    internal = external = 0
    for _, url in _MD_LINK.findall(content):
        if url not in allowed:
            continue
        if url.startswith(_BASE):
            internal += 1
        else:
            external += 1
    return internal, external
