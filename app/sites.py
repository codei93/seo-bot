"""Site profiles — everything that makes one site different from another.

Stored in the bot's own database (`app/store.py`): one row in ``sites`` per
site (identity, voice, link layout, API endpoint, cover-image fallbacks — the
same shape the earlier file-based ``site.json`` held), plus one row per
reference kind in ``site_references`` pointing at a manually prepared ``.md``
file, and ``sites.about_file_path`` pointing at the site's facts file (see
`app/facts.py`). Both kinds of file path accept either a local filesystem path
or an http(s) URL — `app/remote_file.py` is the one place that distinction is
resolved; a site's ``Site`` object just carries the location string.

The pipeline never hardcodes a brand: it receives a `Site` and reads the name,
intro, call-to-action, link layout, cover-image fallbacks, API endpoint, and
reference/data locations from it. Secrets stay out of the database — the API
token comes from the environment (``<SLUG>_API_TOKEN``, e.g.
``DUTYPRICING_API_TOKEN``), and the endpoint URL can be overridden the same
way (``<SLUG>_API_URL``) for local testing — unchanged from the file-based
design.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Mapping

from sqlalchemy.engine import Engine

from . import store

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class SiteError(RuntimeError):
    """Raised when a site's database row is missing or misconfigured."""


@dataclass(frozen=True)
class Vocab:
    """This site's own words for its facts, read straight into the prompt.

    Every field here is a literal the write prompt used to hard-code (as
    DutyPricing's words) and now reads from the site row's ``vocab`` column. A
    site that never sets ``vocab`` gets these same defaults, so an existing
    DutyPricing-shaped site keeps working unconfigured; DutyPricing's own row
    sets them explicitly so nothing about its voice is implicit.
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
    site's own, read from its database row.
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
    api_url: str             # may be empty when supplied through <SLUG>_API_URL
    data_source: str         # exporter name, or "" when the facts file is maintained by hand
    vocab: "Vocab"
    about_file_path: str                # path or URL to this site's facts file (app/facts.py)
    reference_paths: Mapping[str, str]  # kind -> path or URL (app/generation/references.py)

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
            missing.append(f'"api_url" on the {self.name} site row (or {self.env_prefix}_API_URL)')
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


def list_sites(engine: Engine) -> list[str]:
    """Every configured site's slug, sorted."""
    return store.list_site_slugs(engine)


def resolve_site(engine: Engine, site_id: str | None) -> Site:
    """Pick the site for a run: the one named, or the only one that exists."""
    if site_id:
        return load_site(engine, site_id)
    available = list_sites(engine)
    if len(available) == 1:
        return load_site(engine, available[0])
    if not available:
        raise SiteError("No sites configured: the sites table is empty.")
    raise SiteError(
        "More than one site is configured; pass --site. Available: " + ", ".join(available)
    )


def load_site(engine: Engine, site_id: str) -> Site:
    """Load and validate the ``sites`` row for *site_id*."""
    row = store.get_site_row(engine, site_id)
    if row is None:
        available = list_sites(engine)
        hint = f" Available: {', '.join(available)}." if available else ""
        raise SiteError(f"Unknown site {site_id!r}: no row in the sites table.{hint}")
    reference_paths = store.get_reference_paths(engine, site_id)
    return _parse_site(row, reference_paths)


def _text(raw: Mapping, key: str, default: str = "") -> str:
    value = raw.get(key, default)
    return value.strip() if isinstance(value, str) else default


def _parse_site(row: Mapping, reference_paths: Mapping[str, str]) -> Site:
    site_id = _text(row, "slug")
    if not _ID_PATTERN.match(site_id):
        raise SiteError(f"Site {site_id!r}: slug must be lowercase letters, digits, - or _.")

    missing = [k for k in ("name", "base_url", "intro", "topic_scope") if not _text(row, k)]
    if missing:
        raise SiteError(f"Site {site_id!r} is missing required field(s): {', '.join(missing)}.")

    name = _text(row, "name")
    links = row.get("links") if isinstance(row.get("links"), dict) else {}
    blog = links.get("blog") if isinstance(links.get("blog"), dict) else {}
    post_path = _text(links, "post_path", "/blog/{slug}")
    if "{slug}" not in post_path:
        raise SiteError(f"Site {site_id!r}: links.post_path must contain {{slug}}.")

    pages: dict[str, PageLink] = {}
    for axis, page in (links.get("pages") or {}).items():
        if not isinstance(page, dict) or not _text(page, "path") or not _text(page, "anchor"):
            raise SiteError(f"Site {site_id!r}: links.pages.{axis} needs both a path and an anchor.")
        pages[axis] = PageLink(path=_text(page, "path"), anchor=_text(page, "anchor"))

    fallbacks = row.get("image_fallbacks") or []
    if not isinstance(fallbacks, list) or not all(isinstance(q, str) for q in fallbacks):
        raise SiteError(f"Site {site_id!r}: image_fallbacks must be a list of search phrases.")

    return Site(
        id=site_id,
        name=name,
        author=_text(row, "author") or name,
        base_url=_text(row, "base_url").rstrip("/"),
        intro=_text(row, "intro"),
        topic_scope=_text(row, "topic_scope"),
        cta=_text(row, "cta") or name,
        image_fallbacks=tuple(q.strip() for q in fallbacks if q.strip()),
        home_anchor=_text(links, "home_anchor") or name,
        blog_path=_text(blog, "path", "/blog"),
        blog_anchor=_text(blog, "anchor", "blog"),
        post_path=post_path,
        pages=pages,
        api_url=_text(row, "api_url").rstrip("/"),
        data_source=_text(row, "data_source"),
        vocab=_parse_vocab(row.get("vocab"), site_id),
        about_file_path=_text(row, "about_file_path"),
        reference_paths=dict(reference_paths),
    )


def _parse_vocab(raw: object, site_id: str) -> Vocab:
    """Build a `Vocab`, keeping the dataclass defaults for any field not set."""
    if not raw:
        return Vocab()
    if not isinstance(raw, dict):
        raise SiteError(f"Site {site_id!r}: vocab must be an object.")
    defaults = Vocab()
    charges = raw.get("charge_names")
    if charges is not None and (
        not isinstance(charges, list) or not all(isinstance(c, str) and c.strip() for c in charges)
    ):
        raise SiteError(f"Site {site_id!r}: vocab.charge_names must be a list of non-empty strings.")
    return Vocab(
        rate_noun=_text(raw, "rate_noun") or defaults.rate_noun,
        charge_names=tuple(c.strip() for c in charges) if charges else defaults.charge_names,
        formula_name=_text(raw, "formula_name") or defaults.formula_name,
        threshold_label=_text(raw, "threshold_label") or defaults.threshold_label,
        no_threshold_label=_text(raw, "no_threshold_label") or defaults.no_threshold_label,
        image_topic=_text(raw, "image_topic") or defaults.image_topic,
        image_bad_example=_text(raw, "image_bad_example") or defaults.image_bad_example,
    )
