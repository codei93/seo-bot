"""Site profiles — everything that makes one site different from another.

Each site lives in its own folder under `sites/`:

    sites/<id>/site.json      identity, voice-intro, link layout, API endpoint
    sites/<id>/data.json      the site's facts (see `app/facts.py`)
    sites/<id>/references/    voice, banned words, stories, trusted source links

The pipeline never hardcodes a brand: it receives a `Site` and reads the name,
intro, call-to-action, link layout, cover-image fallbacks and API endpoint from
it. Secrets stay out of the folder — the API token comes from the environment
(``<SITE_ID>_API_TOKEN``, e.g. ``DUTYPRICING_API_TOKEN``), and the endpoint URL
can be overridden the same way (``<SITE_ID>_API_URL``) for local testing.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

# Repo-root `sites/` directory. Looked up at call time so tests can point it elsewhere.
SITES_DIR = Path(__file__).resolve().parents[1] / "sites"

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_REQUIRED = ("id", "name", "base_url", "intro", "topic_scope")


class SiteError(RuntimeError):
    """Raised when a site folder is missing, unreadable, or misconfigured."""


@dataclass(frozen=True)
class Vocab:
    """This site's own words for its facts, read straight into the prompt.

    Every field here is a literal the write prompt used to hard-code (as
    DutyPricing's words) and now reads from `site.json`'s ``vocab`` object. A
    site that never sets ``vocab`` gets these same defaults, so an existing
    DutyPricing-shaped site keeps working unconfigured; DutyPricing's own
    `site.json` sets them explicitly so nothing about its voice is implicit.
    """

    rate_noun: str = "tax rates"
    charge_names: tuple[str, ...] = ("duty", "VAT", "excise", "levy")
    formula_name: str = "landed-cost formula"
    threshold_label: str = "De-minimis threshold"
    no_threshold_label: str = "no de-minimis relief"
    image_topic: str = "imports, customs, taxes, or trade"
    image_bad_example: str = "broad terms like 'electronics', or anything with a country name"

    @property
    def formula_adjective(self) -> str:
        """``"landed-cost"`` from ``"landed-cost formula"`` — all but the last word."""
        parts = self.formula_name.split(" ")
        return " ".join(parts[:-1]) if len(parts) > 1 else self.formula_name

    @property
    def charge_list(self) -> str:
        """``"duty, VAT, excise or levy"`` — the charges named as one English list."""
        if not self.charge_names:
            return "any"
        if len(self.charge_names) == 1:
            return self.charge_names[0]
        return ", ".join(self.charge_names[:-1]) + f" or {self.charge_names[-1]}"


@dataclass(frozen=True)
class PageLink:
    """A page on the site tied to one scope axis (e.g. a country page).

    *path* and *anchor* are templates; ``{key}`` and ``{name}`` are filled from
    the scope entity (e.g. ``/{key}`` -> ``/ke``, ``{name} import duty
    calculator`` -> ``Kenya import duty calculator``).
    """

    path: str
    anchor: str


@dataclass(frozen=True)
class Site:
    """Resolved settings for one site. Built by `load_site`.

    Every word the write prompt uses that names this site's own terms — what a
    "rate" is called, which charges apply, what the no-rate-data worked example
    is called, how its de-minimis line reads, what the cover-image brief looks
    like — lives here (`vocab` below), not in `app/generation/prompts.py`. That
    module only has the sentence *shapes*; the words that fill them are the
    site's own, read from `sites/<id>/site.json`.
    """

    id: str
    name: str
    author: str
    base_url: str            # no trailing slash, e.g. https://dutypricing.com/en
    intro: str               # who the writer is (first paragraph of the system prompt)
    topic_scope: str         # what posts may be about (second paragraph)
    cta: str                 # how to name the site's tool in prose, e.g. "the DutyPricing calculator"
    image_fallbacks: tuple[str, ...]
    home_anchor: str
    blog_path: str
    blog_anchor: str
    post_path: str           # must contain {slug}
    pages: Mapping[str, PageLink]
    api_url: str             # may be empty when supplied through <ID>_API_URL
    data_source: str         # exporter name, or "" when data.json is maintained by hand
    vocab: "Vocab"
    dir: Path

    # ── Paths ────────────────────────────────────────────────────────────────

    @property
    def references_dir(self) -> Path:
        return self.dir / "references"

    @property
    def data_path(self) -> Path:
        return self.dir / "data.json"

    @property
    def keywords_path(self) -> Path:
        """This site's keyword ledger — every keyword it has ever published under."""
        return self.dir / "keywords.csv"

    # ── URLs ─────────────────────────────────────────────────────────────────

    def post_url(self, slug: str) -> str:
        """Public URL of a post on this site."""
        return f"{self.base_url}{self.post_path.format(slug=slug)}"

    def blog_url(self) -> str:
        return f"{self.base_url}{self.blog_path}"

    def page_link(self, axis: str, key: str, name: str) -> tuple[str, str] | None:
        """``(url, anchor)`` of the page for *axis*/*key*, or None if the site has none."""
        page = self.pages.get(axis)
        if page is None:
            return None
        url = f"{self.base_url}{page.path.format(key=key, name=name)}"
        return url, page.anchor.format(key=key, name=name)

    # ── API endpoint (secrets come from the environment) ─────────────────────

    @property
    def env_prefix(self) -> str:
        """Environment-variable prefix: ``dutypricing`` -> ``DUTYPRICING``."""
        return re.sub(r"[^A-Z0-9]", "_", self.id.upper())

    def resolved_api_url(self) -> str:
        override = os.getenv(f"{self.env_prefix}_API_URL", "").strip().rstrip("/")
        return override or self.api_url

    def api_token(self) -> str:
        return os.getenv(f"{self.env_prefix}_API_TOKEN", "").strip()

    def api_problem(self) -> str | None:
        """Why the bot cannot publish to this site yet, or None when it can."""
        missing: list[str] = []
        if not self.resolved_api_url():
            missing.append(f'"api.url" in {self.dir / "site.json"} (or {self.env_prefix}_API_URL)')
        if not self.api_token():
            missing.append(f"{self.env_prefix}_API_TOKEN")
        if not missing:
            return None
        return f"{self.name} API is not configured. Set " + " and ".join(missing) + "."

    def require_api(self) -> None:
        """Raise `SiteError` if the bot has nowhere to send posts."""
        problem = self.api_problem()
        if problem:
            raise SiteError(problem)


# ── Loading ──────────────────────────────────────────────────────────────────


def _root(root: Path | str | None) -> Path:
    return Path(root) if root else SITES_DIR


def list_sites(root: Path | str | None = None) -> list[str]:
    """IDs of every folder under `sites/` that has a ``site.json``, sorted."""
    base = _root(root)
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if (p / "site.json").is_file())


def resolve_site(site_id: str | None, root: Path | str | None = None) -> Site:
    """Pick the site for a run: the one named, or the only one that exists."""
    if site_id:
        return load_site(site_id, root)
    available = list_sites(root)
    if len(available) == 1:
        return load_site(available[0], root)
    if not available:
        raise SiteError(
            f"No sites configured: expected a sites/<id>/site.json under {_root(root)}."
        )
    raise SiteError(
        "More than one site is configured; pass --site. Available: " + ", ".join(available)
    )


def load_site(site_id: str, root: Path | str | None = None) -> Site:
    """Load and validate ``sites/<site_id>/site.json``."""
    folder = _root(root) / site_id
    path = folder / "site.json"
    if not path.is_file():
        available = list_sites(root)
        hint = f" Available: {', '.join(available)}." if available else ""
        raise SiteError(f"Unknown site {site_id!r}: {path} does not exist.{hint}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise SiteError(f"Cannot read {path}: {err}") from err
    if not isinstance(raw, dict):
        raise SiteError(f"{path} must contain a JSON object.")
    return _parse_site(raw, folder)


def _text(raw: dict, key: str, default: str = "") -> str:
    value = raw.get(key, default)
    return value.strip() if isinstance(value, str) else default


def _parse_site(raw: dict, folder: Path) -> Site:
    path = folder / "site.json"
    missing = [k for k in _REQUIRED if not _text(raw, k)]
    if missing:
        raise SiteError(f"{path} is missing required field(s): {', '.join(missing)}.")

    site_id = _text(raw, "id")
    if not _ID_PATTERN.match(site_id):
        raise SiteError(f"{path}: id {site_id!r} must be lowercase letters, digits, - or _.")
    if site_id != folder.name:
        raise SiteError(f"{path}: id {site_id!r} must match its folder name {folder.name!r}.")

    name = _text(raw, "name")
    links = raw.get("links") if isinstance(raw.get("links"), dict) else {}
    blog = links.get("blog") if isinstance(links.get("blog"), dict) else {}
    post_path = _text(links, "post_path", "/blog/{slug}")
    if "{slug}" not in post_path:
        raise SiteError(f"{path}: links.post_path must contain {{slug}}.")

    pages: dict[str, PageLink] = {}
    for axis, page in (links.get("pages") or {}).items():
        if not isinstance(page, dict) or not _text(page, "path") or not _text(page, "anchor"):
            raise SiteError(f"{path}: links.pages.{axis} needs both a path and an anchor.")
        pages[axis] = PageLink(path=_text(page, "path"), anchor=_text(page, "anchor"))

    fallbacks = raw.get("image_fallbacks") or []
    if not isinstance(fallbacks, list) or not all(isinstance(q, str) for q in fallbacks):
        raise SiteError(f"{path}: image_fallbacks must be a list of search phrases.")

    api = raw.get("api") if isinstance(raw.get("api"), dict) else {}

    return Site(
        id=site_id,
        name=name,
        author=_text(raw, "author") or name,
        base_url=_text(raw, "base_url").rstrip("/"),
        intro=_text(raw, "intro"),
        topic_scope=_text(raw, "topic_scope"),
        cta=_text(raw, "cta") or name,
        image_fallbacks=tuple(q.strip() for q in fallbacks if q.strip()),
        home_anchor=_text(links, "home_anchor") or name,
        blog_path=_text(blog, "path", "/blog"),
        blog_anchor=_text(blog, "anchor", "blog"),
        post_path=post_path,
        pages=pages,
        api_url=_text(api, "url").rstrip("/"),
        data_source=_text(raw, "data_source"),
        vocab=_parse_vocab(raw.get("vocab"), path),
        dir=folder,
    )


def _parse_vocab(raw: object, path: Path) -> Vocab:
    """Build a `Vocab`, keeping the dataclass defaults for any field not set."""
    if raw is None:
        return Vocab()
    if not isinstance(raw, dict):
        raise SiteError(f"{path}: vocab must be an object.")
    defaults = Vocab()
    charges = raw.get("charge_names")
    if charges is not None and (
        not isinstance(charges, list) or not all(isinstance(c, str) and c.strip() for c in charges)
    ):
        raise SiteError(f"{path}: vocab.charge_names must be a list of non-empty strings.")
    return Vocab(
        rate_noun=_text(raw, "rate_noun") or defaults.rate_noun,
        charge_names=tuple(c.strip() for c in charges) if charges else defaults.charge_names,
        formula_name=_text(raw, "formula_name") or defaults.formula_name,
        threshold_label=_text(raw, "threshold_label") or defaults.threshold_label,
        no_threshold_label=_text(raw, "no_threshold_label") or defaults.no_threshold_label,
        image_topic=_text(raw, "image_topic") or defaults.image_topic,
        image_bad_example=_text(raw, "image_bad_example") or defaults.image_bad_example,
    )
