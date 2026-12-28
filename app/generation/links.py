"""Internal + external link building and validation.

The brief requires 3–5 internal links and 2–3 external authoritative links per
post. The bot has no in-repo routes — each site renders its own posts — so we
build links *deterministically* from what the bot already holds: the site's
link layout (the site's own database row), the scope entities, the site's
already-published posts (its facts file), and a curated external allow-list
(its `sources` reference file). The exact URLs are handed to the writer;
`validate_links` then strips anything the model emits that isn't on the supplied
set, so a hallucinated slug can never ship a 404.
"""

from __future__ import annotations

import re

from ..facts import SiteData
from ..models import Country, Entity, Link, LinkContext, Provider
from ..sites import Site
from .references import Refs, refs_for

# Minimums the writer should hit (soft — surfaced, not hard-enforced).
MIN_INTERNAL = 3
MIN_EXTERNAL = 2

# Related posts offered per article.
_MAX_RELATED = 3


def build_internal_links(
    site: Site,
    data: SiteData,
    country: Country | None,
    *,
    current_slug: str = "",
    provider: Provider | None = None,
) -> list[Link]:
    """Build the internal-link set: home, blog index, scope page, related posts.

    Always yields at least two (home + blog index), plus the country page when
    the post targets a country and the site has one. A provider-only post has no
    provider page to link to, so the 3-internal minimum is instead met by related
    posts, and the anchors lean on the site's tool rather than a country name.
    """
    links: list[Link] = [
        Link(url=site.base_url, suggested_anchor=site.home_anchor),
        Link(url=site.blog_url(), suggested_anchor=site.blog_anchor),
    ]
    if country is not None:
        page = site.page_link("country", country.id, country.name)
        if page is not None:
            links.append(Link(url=page[0], suggested_anchor=page[1]))
    links += _related_posts(data, country, current_slug, provider)
    return links


def _related_posts(
    data: SiteData,
    country: Country | None,
    current_slug: str,
    provider: Provider | None = None,
) -> list[Link]:
    """Up to 3 recent published posts on the same axis.

    Filters by country when the post has one, else by provider — so a
    provider-only post still gets real related links (other posts about the same
    marketplace) rather than falling back to just home + blog index. With neither
    axis the list is empty: an unfiltered "recent posts" list isn't *related* to
    anything, and a weak model given irrelevant anchors links them badly.
    """
    if country is not None:
        axis, key = "country", country.id
    elif provider is not None:
        axis, key = "provider", provider.id
    else:
        return []

    out: list[Link] = []
    for post in data.posts:  # already newest-first
        if post.scope.get(axis) != key or post.slug == current_slug:
            continue
        out.append(Link(url=post.url, suggested_anchor=post.title))
        if len(out) >= _MAX_RELATED:
            break
    return out


def build_links(
    site: Site,
    data: SiteData,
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
    refs = refs or refs_for(site)
    internal = build_internal_links(
        site, data, country, current_slug=current_slug, provider=provider
    )
    external = refs.pick_sources(
        country.name if country else "", country.code if country else "", limit=3
    )
    return LinkContext(internal=tuple(internal), external=tuple(external))


def build_scope_internal_links(
    site: Site,
    data: SiteData,
    entity_scope: tuple[tuple[str, Entity], ...],
    *,
    current_slug: str = "",
) -> list[Link]:
    """Internal links for a custom-axis post: home, blog, axis pages, related posts."""
    links: list[Link] = [
        Link(url=site.base_url, suggested_anchor=site.home_anchor),
        Link(url=site.blog_url(), suggested_anchor=site.blog_anchor),
    ]
    extra: dict[str, str] = {}
    for axis, entity in entity_scope:
        extra[f"{axis}_key"] = entity.key
        extra[f"{axis}_name"] = entity.name
    for axis, entity in entity_scope:
        page = site.page_link(axis, entity.key, entity.name, extra=extra)
        if page is not None:
            links.append(Link(url=page[0], suggested_anchor=page[1]))

    # Related posts: prefer the ones sharing the most axes with this post,
    # keeping newest-first order within the same score.
    scored: list[tuple[int, int, Link]] = []
    for index, post in enumerate(data.posts):  # already newest-first
        if post.slug == current_slug:
            continue
        score = sum(
            1 for axis, entity in entity_scope if post.scope.get(axis) == entity.key
        )
        if score:
            scored.append(
                (score, index, Link(url=post.url, suggested_anchor=post.title))
            )
    scored.sort(key=lambda item: (-item[0], item[1]))
    links += [link for _, _, link in scored[:_MAX_RELATED]]
    return links


def build_scope_links(
    site: Site,
    data: SiteData,
    entity_scope: tuple[tuple[str, Entity], ...],
    *,
    current_slug: str = "",
    refs: Refs | None = None,
) -> LinkContext:
    """Assemble internal + external links for a custom-axis target."""
    refs = refs or refs_for(site)
    internal = build_scope_internal_links(
        site, data, entity_scope, current_slug=current_slug
    )
    source_entity = next(
        (e for axis, e in entity_scope if axis in ("destination", "country")), None
    )
    if source_entity is None and entity_scope:
        source_entity = entity_scope[0][1]
    name = source_entity.name if source_entity else ""
    code = str(source_entity.attrs.get("code", "")) if source_entity else ""
    external = refs.pick_sources(name, code, limit=3)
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


def count_links(content: str, allowed: set[str], base_url: str) -> tuple[int, int]:
    """Count (internal, external) allowed links present in `content`.

    Used for the soft-target check + progress trace. 'Internal' means an allowed
    URL under *base_url* (the site root); every other allowed URL is external.
    """
    internal = external = 0
    for _, url in _MD_LINK.findall(content):
        if url not in allowed:
            continue
        if url.startswith(base_url):
            internal += 1
        else:
            external += 1
    return internal, external
