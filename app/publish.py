"""Assembles a post and sends it to the site's API endpoint.

The bot never writes to any site's database. It POSTs one JSON payload to
the site's own endpoint (see `context/architecture.md`) and the site decides how to
store it: DutyPricing maps the scope keys to its rows and inserts into
`blog_posts`, another site might call WordPress. Posts land as drafts by
default; `published=True` adds `"is_published": true` so an opted-in site
publishes the post immediately instead of holding it for review.

Before anything is sent, the draft passes the same checks as before:

- A draft whose category doesn't resolve to a real category is rejected —
  except on a post that was never category-scoped, where an empty category is
  the contract being met (see `publish_draft`'s `category_expected`).
- A post with no country, category or provider is rejected: it would be filed
  under nothing and be unreachable by any filter on the site.

The endpoint answers 201 (created, with the post's `url`), 409 (a post with that
slug already exists — reported as a skip, not an error), 401/403 (bad token),
or an error. Transient failures (network, 429, 5xx) are retried; permanent ones
are not.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Mapping

import requests
from slugify import slugify

from .generation.keywords import normalize
from .models import Category, Country, Draft, Provider
from .sites import Site

# Average adult reading speed; used to estimate read_time_mins from word count.
_WORDS_PER_MINUTE = 200

# Per-request timeout for the site's API, in seconds.
_API_TIMEOUT = 60


@dataclass(frozen=True)
class PublishResult:
    """Outcome of attempting to publish one draft."""

    slug: str
    status: str  # "created" | "skipped-duplicate" | "rejected" | "failed"
    detail: str = ""
    url: str = ""


def _read_time(content: str) -> int:
    """Estimate read time in minutes from the body word count (min 1)."""
    words = len(content.split())
    return max(1, round(words / _WORDS_PER_MINUTE))


def _compose_body(draft: Draft, keyword: str) -> str:
    """Prepend the TL;DR as a leading blockquote so it renders with no client change.

    Folding the TL;DR into `content` as a `> **Quick answer:**` block means a site
    needs no extra field to show it (the separate `tldr` is also sent for sites
    that would rather render it themselves). If the body already opens with the
    TL;DR (some models echo it), don't double it.

    If the target *keyword* is absent from the tldr it is prepended to the
    first sentence so the quick answer always leads with the keyword.
    """
    body = draft.content.strip()
    if not draft.tldr or "**Quick answer:**" in body[:200]:
        return body

    tldr = draft.tldr.strip()
    kw = keyword.strip()
    if kw and normalize(kw) not in normalize(tldr):
        tldr = f"{kw} — {tldr[0].lower() + tldr[1:]}" if tldr else kw

    return f"> **Quick answer:** {tldr}\n\n{body}"


def _resolve_category(draft_category: str, categories: list[Category]) -> Category | None:
    """Match the model's category string to a real category (case-insensitive).

    Returns None when the model invented a category the site doesn't carry — the
    signal `publish_draft` uses to reject an off-niche draft.
    """
    target = draft_category.strip().casefold()
    for c in categories:
        if c.name.casefold() == target or c.slug.casefold() == target:
            return c
    return None


def idempotency_key(site_id: str, keyword: str) -> str:
    """Stable key for "this keyword on this site", sent as ``Idempotency-Key``.

    Normalised so "Kenya Import Duty" and " kenya  import duty " are the same
    request. An endpoint may use it to make a retried POST harmless; the slug
    uniqueness check is the fallback for endpoints that don't.
    """
    digest = hashlib.sha256(f"{site_id}\n{normalize(keyword)}".encode("utf-8"))
    return digest.hexdigest()[:32]


def build_payload(
    draft: Draft,
    site: Site,
    *,
    country: Country | None = None,
    category: Category | None = None,
    provider: Provider | None = None,
    cover_url: str | None,
    keyword: str,
    secondary_keywords: tuple[str, ...] = (),
    published: bool = False,
    scope: Mapping[str, str] | None = None,
) -> dict:
    """Assemble the JSON body sent to the site's endpoint. Pure (no I/O).

    `scope` carries only the axes the post is actually about, as entity keys
    (the same keys as the site's `data.json`); the endpoint maps them to its own
    records. When *scope* is given (a custom-axis site) it is used verbatim
    instead of building the legacy country/category/provider scope.
    `is_published` is omitted by default so posts arrive as drafts;
    *published=True* adds it explicitly for sites that support immediate
    publication.
    """
    body = _compose_body(draft, keyword)
    if scope is not None:
        scope_dict = {str(k): str(v) for k, v in scope.items() if v}
    else:
        scope_dict = {}
        if country is not None:
            scope_dict["country"] = country.id
        if category is not None:
            scope_dict["category"] = category.id
        if provider is not None:
            scope_dict["provider"] = provider.id

    payload = {
        "title": draft.title,
        "slug": slugify(draft.title),
        "content": body,
        "meta_description": draft.meta_description or None,
        "tldr": draft.tldr or None,
        "faqs": [dict(f) for f in draft.faqs],
        "cover_image_url": cover_url,
        "author": site.author,
        "read_time_mins": _read_time(body),
        "keyword": keyword,
        "secondary_keywords": list(secondary_keywords),
        "scope": scope_dict,
    }
    if published:
        payload["is_published"] = True
    return payload


def publish_draft(
    site: Site,
    draft: Draft,
    country: Country | None,
    categories: list[Category],
    cover_url: str | None,
    *,
    keyword: str,
    secondary_keywords: tuple[str, ...] = (),
    dry_run: bool = False,
    provider: Provider | None = None,
    category_expected: bool = True,
    retries: int = 2,
    backoff: float = 2.0,
    published: bool = False,
) -> PublishResult:
    """Validate a draft and send it to the site's API. Nothing is sent on `dry_run`.

    `dry_run` runs every check and assembles the payload but stops before the
    request, so `main --dry-run` is side-effect free.

    *published* is False by default (send a draft). Pass True to include
    ``is_published: true`` in the payload so a supporting site publishes
    immediately instead of holding the post for review.

    *category_expected* is False for an all-category post (provider-only, or a
    country post with no category): the model was told to return an empty
    category, so the off-niche post-filter is skipped and no category is sent. It
    still applies whenever a category *was* expected, so the original guard — a
    model inventing a category the site doesn't carry — is unchanged. If the
    model volunteers a real category on an unscoped post we keep it; an invented
    one is dropped rather than failing the draft, since the category was never
    the point of the article.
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
        # one, otherwise send none.
        category = _resolve_category(draft.category, categories) if draft.category else None

    # Every axis null would leave the post unreachable by any site filter.
    if country is None and provider is None and category is None:
        return PublishResult(
            slug, "rejected", "draft has no country, category, or provider to file it under"
        )

    payload = build_payload(
        draft, site,
        country=country, category=category, provider=provider,
        cover_url=cover_url, keyword=keyword, secondary_keywords=secondary_keywords,
        published=published,
    )

    if dry_run:
        return PublishResult(slug, "created", "dry-run (not sent)")

    return _send(site, payload, idempotency_key(site.id, keyword), retries=retries, backoff=backoff)


def publish_scope_draft(
    site: Site,
    draft: Draft,
    scope: Mapping[str, str],
    cover_url: str | None,
    *,
    keyword: str,
    secondary_keywords: tuple[str, ...] = (),
    dry_run: bool = False,
    retries: int = 2,
    backoff: float = 2.0,
    published: bool = False,
) -> PublishResult:
    """Validate and send a draft for a custom-axis site (see `publish_draft`)."""
    slug = slugify(draft.title)
    clean = {str(k): str(v) for k, v in scope.items() if v}
    if not clean:
        return PublishResult(
            slug, "rejected", "draft has no scope entities to file it under"
        )

    payload = build_payload(
        draft, site,
        cover_url=cover_url, keyword=keyword, secondary_keywords=secondary_keywords,
        published=published, scope=clean,
    )
    if dry_run:
        return PublishResult(slug, "created", "dry-run (not sent)")
    return _send(site, payload, idempotency_key(site.id, keyword), retries=retries, backoff=backoff)


def _send(site: Site, payload: dict, key: str, *, retries: int, backoff: float) -> PublishResult:
    """POST *payload* to the site's endpoint, retrying transient failures."""
    slug = payload["slug"]
    problem = site.api_problem()
    if problem:
        return PublishResult(slug, "failed", problem)

    headers = {
        "Authorization": f"Bearer {site.api_token}",
        "Content-Type": "application/json",
        "Idempotency-Key": key,
    }
    url = site.resolved_api_url()

    last = "unknown error"
    for attempt in range(retries + 1):
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=_API_TIMEOUT)
        except requests.RequestException as err:
            last = f"network error ({err.__class__.__name__})"
        else:
            status = resp.status_code
            if status in (200, 201):
                return PublishResult(slug, "created", url=_post_url(resp))
            if status == 409:
                return PublishResult(
                    slug, "skipped-duplicate", f"{site.name} already has a post with this slug"
                )
            if status in (401, 403):
                return PublishResult(
                    slug, "failed",
                    f"auth rejected (HTTP {status}); check api_token on the {site.name} site row",
                )
            if status == 429 or status >= 500:
                last = f"HTTP {status}"
            else:
                return PublishResult(slug, "failed", f"HTTP {status}: {_snippet(resp)}")

        if attempt < retries:
            time.sleep(backoff * (2**attempt))

    return PublishResult(slug, "failed", f"{last} after {retries + 1} attempt(s)")


def _post_url(resp: requests.Response) -> str:
    """The post's URL from a 2xx response body, or '' if the body has none."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    return str(body.get("url") or "") if isinstance(body, dict) else ""


def _snippet(resp: requests.Response) -> str:
    """First 200 chars of an error body, whitespace-collapsed."""
    return " ".join((resp.text or "").split())[:200] or "(empty body)"
