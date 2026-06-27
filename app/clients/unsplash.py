"""Unsplash cover-image lookup.

Given the model's `image_query`, picks a relevant photo and returns a stable
hotlink URL suitable for `blog_posts.cover_image_url`. Unsplash's API terms
require triggering the photo's `download_location` endpoint when an image is
"used"; we do that on a best-effort basis so the bot stays compliant.

Cover images are optional — if Unsplash isn't configured or returns nothing,
`fetch_cover` returns None and the post is still inserted (just coverless).
"""

from __future__ import annotations

import random

import requests

from config import Config

_SEARCH_URL = "https://api.unsplash.com/search/photos"


def fetch_cover(cfg: Config, *queries: str) -> str | None:
    """Return a cover-image URL, trying each query in turn until one hits.

    Narrow model-supplied queries sometimes return zero results (e.g.
    "electronics" alone), so callers pass progressively broader fallbacks and
    we use the first that matches. Uses `urls.regular` (≈1080px wide) — a good
    fit for the blog's CSS background cover. All failures (no key, network
    error, no results) collapse to None so a flaky image service never blocks
    publishing.
    """
    if not cfg.unsplash_key:
        return None

    for query in queries:
        if not query or not query.strip():
            continue
        photo = _search_one(cfg, query.strip())
        if photo is None:
            continue
        _trigger_download(cfg, photo)
        url = photo.get("urls", {}).get("regular")
        if url:
            return url
    return None


def _search_one(cfg: Config, query: str) -> dict | None:
    """Return a random landscape photo object for `query`, or None.

    Fetches up to 5 top results and picks one at random so the same query
    returns different images across posts.
    """
    try:
        resp = requests.get(
            _SEARCH_URL,
            params={"query": query, "per_page": 5, "orientation": "landscape"},
            headers={"Authorization": f"Client-ID {cfg.unsplash_key}"},
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
    except (requests.RequestException, ValueError):
        return None
    return random.choice(results) if results else None


def _trigger_download(cfg: Config, photo: dict) -> None:
    """Hit the photo's download_location to comply with Unsplash API terms."""
    location = (photo.get("links") or {}).get("download_location")
    if not location:
        return
    try:
        requests.get(
            location,
            headers={"Authorization": f"Client-ID {cfg.unsplash_key}"},
            timeout=10,
        )
    except requests.RequestException:
        pass
