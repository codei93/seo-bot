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

from ..models import Country, Link, LinkContext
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
    db: "Client | None", country: Country, *, current_slug: str = ""
) -> list[Link]:
    """Build the internal-link set: home, blog index, country page, related posts.

    Always yields at least three (home + blog index + country page), so the
    3-internal minimum is satisfiable even on a fresh DB. Related posts are a
    best-effort query — any DB error degrades to the static three.
    """
    links: list[Link] = [
        Link(url=_BASE, suggested_anchor="DutyPricing import duty calculator"),
        Link(url=f"{_BASE}/blog", suggested_anchor="import duty guides"),
        Link(
            url=f"{_BASE}/{_country_segment(country)}",
            suggested_anchor=f"{country.name} import duty calculator",
        ),
    ]
    links += _related_posts(db, country, current_slug)
    return links


def _related_posts(db: "Client | None", country: Country, current_slug: str) -> list[Link]:
    """Up to 3 recent published posts for the same country (best-effort)."""
    if db is None:
        return []
    try:
        res = (
            db.table("blog_posts")
            .select("slug, title")
            .eq("country_id", country.id)
            .eq("is_published", True)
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
    country: Country,
    category: str,
    *,
    current_slug: str = "",
    refs: Refs | None = None,
) -> LinkContext:
    """Assemble the full internal + external link context for one article."""
    refs = refs or default_refs()
    internal = build_internal_links(db, country, current_slug=current_slug)
    external = refs.pick_sources(country.name, country.code, limit=3)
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
