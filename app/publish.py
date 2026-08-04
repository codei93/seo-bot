"""Assembles and inserts a draft blog post.

Turns a validated `Draft` into a `blog_posts` row, resolving the UUID foreign
keys (`country_id`, `category_id`, `provider_id`), computing read time, deduping
by slug, and forcing the post to land as a *draft* — `is_published = false`,
`published_at = None` — so a human reviews it before it goes live.

All three FKs are nullable: a post may be scoped by any combination of country,
category, and provider, but at least one must be set or it is rejected.

After a successful insert the function also calls the Next.js revalidation
endpoint so the public site's `unstable_cache` (1-hour TTL) is busted
immediately instead of waiting for the next cache expiry.

The post-filter here is the belt-and-suspenders half of niche enforcement: a
draft whose category doesn't resolve to a real `categories` row is rejected —
except on a post that was never category-scoped, where an empty category is the
contract being met (see `publish_draft`'s `category_expected`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import requests
from slugify import slugify

from . import db as db_mod
from .models import Category, Country, Draft, Provider

# Type-only: the supabase Client is only used in annotations here.
if TYPE_CHECKING:
    from supabase import Client

# Average adult reading speed; used to estimate read_time_mins from word count.
_WORDS_PER_MINUTE = 200


@dataclass(frozen=True)
class PublishResult:
    """Outcome of attempting to publish one draft."""

    slug: str
    status: str  # "created" | "skipped-duplicate" | "rejected"
    detail: str = ""


def _read_time(content: str) -> int:
    """Estimate read time in minutes from the body word count (min 1)."""
    words = len(content.split())
    return max(1, round(words / _WORDS_PER_MINUTE))


def _compose_body(draft: Draft) -> str:
    """Prepend the TL;DR as a leading blockquote so it renders with no client change.

    `tldr` has no DB column; folding it into `content` as a `> **Quick answer:**`
    block keeps the cross-repo surface to exactly one new column (`faqs`). If the
    body already opens with the TL;DR (some models echo it), don't double it.

    If the target keyword (``draft.title``) is absent from the tldr it is
    prepended to the first sentence so the quick answer always leads with the
    keyword.
    """
    body = draft.content.strip()
    if not draft.tldr or "**Quick answer:**" in body[:200]:
        return body

    tldr = draft.tldr.strip()
    kw = draft.title.strip()
    if kw and kw.lower() not in tldr.lower():
        tldr = f"{kw} — {tldr[0].lower() + tldr[1:]}"

    return f"> **Quick answer:** {tldr}\n\n{body}"


def _resolve_category(draft_category: str, categories: list[Category]) -> Category | None:
    """Match the model's category string to a real category (case-insensitive).

    Returns None when the model invented a category we don't carry — the signal
    `publish_draft` uses to reject an off-niche draft.
    """
    target = draft_category.strip().casefold()
    for c in categories:
        if c.name.casefold() == target or c.slug.casefold() == target:
            return c
    return None


def build_row(
    draft: Draft, country: Country | None, category: Category | None, cover_url: str | None, author: str,
    publish: bool = False, provider: Provider | None = None,
) -> dict:
    """Assemble the `blog_posts` insert payload for a draft.

    When *publish* is ``True`` the post is set live immediately via
    ``is_published = True`` / ``published_at = now``.  Otherwise it lands as a
    draft (``is_published = False`` / ``published_at = None``).

    The TL;DR is folded into the body (`_compose_body`). The structured `faqs`
    column is always written from the draft's faqs tuple.

    All three scope FKs are nullable, so *country*, *category*, and *provider*
    are each written as null when absent — a provider-only post carries only
    `provider_id`.

    Omits `id` and `updated_at` so Postgres fills its defaults.  Pure (no
    I/O) for easy review.
    """
    from datetime import datetime, timezone
    body = _compose_body(draft)
    row = {
        "title": draft.title,
        "slug": slugify(draft.title),
        "content": body,
        "meta_description": draft.meta_description or None,
        "cover_image_url": cover_url,
        "author": author,
        "read_time_mins": _read_time(body),
        "is_featured": False,
        "is_published": publish,
        "published_at": datetime.now(timezone.utc).isoformat() if publish else None,
        "country_id": country.id if country else None,
        "category_id": category.id if category else None,
        "provider_id": provider.id if provider else None,
        "faqs": [dict(f) for f in draft.faqs] or None,
    }
    return row


def _revalidate(site_url: str, token: str, tag: str) -> None:
    """Tell the Next.js server to bust the cache for `tag`.

    Called after a successful insert so the public site picks up the new
    post immediately instead of waiting for the 1-hour `unstable_cache` TTL.
    Failures are logged but never crash the caller — a missed revalidation
    is at worst a 1-hour delay in the post appearing.
    """
    if not site_url or not token:
        return
    try:
        resp = requests.post(
            f"{site_url}/api/revalidate?tag={tag}",
            headers={"authorization": f"Bearer {token}"},
            timeout=10,
        )
        if not resp.ok:
            print(f"  ! revalidation failed ({resp.status_code}): {resp.text[:200]}")
    except requests.RequestException as err:
        print(f"  ! revalidation error: {err}")


def publish_draft(
    db: Client,
    draft: Draft,
    country: Country | None,
    categories: list[Category],
    cover_url: str | None,
    author: str,
    *,
    dry_run: bool = False,
    publish: bool = False,
    site_url: str = "",
    revalidation_token: str = "",
    provider: Provider | None = None,
    category_expected: bool = True,
) -> PublishResult:
    """Validate, dedupe, and insert a draft. No DB write when `dry_run`.

    Order matters: reject off-niche category first, then skip duplicate slugs,
    then insert. `dry_run` runs every check and assembles the row but stops
    before the insert so `main --dry-run` is side-effect free.

    *category_expected* is False for an all-category post (provider-only, or a
    country post with no category): the model was told to return an empty
    category, so the off-niche post-filter is skipped and `category_id` lands
    null. It still applies whenever a category *was* expected, so the original
    guard — a model inventing a category we don't carry — is unchanged. If the
    model volunteers a real category on an unscoped post we keep it; an invented
    one is dropped rather than failing the draft, since the category was never
    the point of the article.

    A post with no country, no category, and no provider is rejected: it would
    be filed nowhere and appear under no filter on the site.

    When `site_url` and `revalidation_token` are provided the function calls
    `{site_url}/api/revalidate?tag=posts` after a successful insert to bust
    the Next.js cache immediately.
    """
    slug = slugify(draft.title)

    if category_expected:
        # Post-filter: an unresolvable category means the model strayed off-niche.
        category = _resolve_category(draft.category, categories)
        if category is None:
            return PublishResult(
                slug, "rejected", f"category {draft.category!r} is not a known category"
            )
    else:
        # Unscoped post: accept a real category if the model happened to name
        # one, otherwise file it with a null category_id.
        category = _resolve_category(draft.category, categories) if draft.category else None

    # Every axis null would leave the post unreachable by any site filter.
    if country is None and provider is None and category is None:
        return PublishResult(
            slug, "rejected", "draft has no country, category, or provider to file it under"
        )

    if db_mod.slug_exists(db, slug):
        return PublishResult(slug, "skipped-duplicate", "slug already in blog_posts")

    row = build_row(
        draft, country, category, cover_url, author, publish=publish, provider=provider
    )

    if dry_run:
        return PublishResult(slug, "created", "dry-run (not inserted)")

    db_mod.insert_draft(db, row)
    _revalidate(site_url, revalidation_token, "posts")
    return PublishResult(slug, "created")
