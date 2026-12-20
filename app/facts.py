"""A site's facts, read one uniform way regardless of where the file lives.

Every site — DutyPricing included — gives the pipeline the same three things
before a word is written:

- **axes**: the named things a post can be about (countries, categories,
  marketplaces, products…), each a list of entities with a stable ``key``.
- **facts**: statements the article may quote, each scoped to entities and
  carrying its ``source`` and ``updated`` date. The model is told to quote these
  and nothing else; anything not here is not a fact the bot may state.
- **posts**: the site's already-published posts, used for internal links.

File format (schema 1)::

    {
      "schema": 1,
      "site": "dutypricing",
      "generated_at": "2026-12-12T08:00:00+00:00",
      "axes": {
        "country":  [{"key": "ke", "name": "Kenya",
                      "attrs": {"code": "KE", "currency_code": "KES", "de_minimis_usd": 100}}],
        "category": [{"key": "electronics", "name": "Electronics"}],
        "provider": [{"key": "aliexpress", "name": "AliExpress",
                      "attrs": {"url": "https://www.aliexpress.com"}}]
      },
      "facts": [
        {"scope": {"country": "ke", "category": "electronics"},
         "label": "Electronics",
         "text": "25% import duty, 16% VAT, 0% excise, 0% levy",
         "source": "DutyPricing database (tax_rates)", "updated": "2026-12-12"}
      ],
      "posts": [
        {"slug": "kenya-electronics-duty", "title": "...", "url": "https://...",
         "scope": {"country": "ke"}, "published_at": "2026-11-01T00:00:00+00:00"}
      ]
    }

A site with no database writes this file by hand (``axes`` may be empty and a
fact's ``scope`` may be ``{}`` for facts that apply everywhere). For DutyPricing
it is generated from Supabase by ``python -m app.export_data``.

Where the file actually lives — a local path, or an http(s) URL if it's hosted
elsewhere — is `sites.about_file_path` in the bot's own database (`app/sites.py`
resolves it onto `Site.about_file_path`); this module only reads and queries
its *content*, via `app/remote_file.py`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from .models import Category, Country, Provider
from .remote_file import FetchError, fetch_text
from .sites import Site

SCHEMA_VERSION = 1

# `data.json` older than this triggers a "refresh it" warning (never an error).
STALE_AFTER_DAYS = 30


class DataError(RuntimeError):
    """Raised when a site's data.json is missing or malformed."""


@dataclass(frozen=True)
class Entity:
    """One thing on an axis, e.g. Kenya on the ``country`` axis."""

    key: str                       # stable identifier, sent to the site's API
    name: str                      # human name, used in prose
    attrs: Mapping[str, Any]       # extra columns (currency, URL, …)


@dataclass(frozen=True)
class Fact:
    """One quotable statement, scoped to entities (``{}`` = applies everywhere)."""

    scope: Mapping[str, str]       # axis -> entity key
    label: str
    text: str
    source: str = ""
    updated: str = ""


@dataclass(frozen=True)
class PostRef:
    """An already-published post on the site (for internal linking)."""

    slug: str
    title: str
    url: str
    scope: Mapping[str, str]
    published_at: str = ""


@dataclass(frozen=True)
class SiteData:
    """Everything the pipeline knows about a site before writing."""

    site_id: str
    generated_at: str
    axes: Mapping[str, tuple[Entity, ...]]
    facts: tuple[Fact, ...]
    posts: tuple[PostRef, ...]

    # ── Generic access ───────────────────────────────────────────────────────

    def entities(self, axis: str) -> tuple[Entity, ...]:
        return self.axes.get(axis, ())

    def find(self, axis: str, identifier: str) -> Entity | None:
        """Match an entity by key, name or ``attrs.code`` (case-insensitive)."""
        wanted = identifier.strip().casefold()
        for e in self.entities(axis):
            if wanted in (e.key.casefold(), e.name.casefold(), str(e.attrs.get("code", "")).casefold()):
                return e
        return None

    def facts_for(self, scope: Mapping[str, str], *, exact: bool = False) -> list[Fact]:
        """Facts that apply to *scope* (axis -> entity key).

        Default: a fact applies when every axis it names is present in *scope*
        with the same key, so a general fact (``{}``) applies to every post and
        a ``{country: ke}`` fact applies to any post that includes Kenya.
        With ``exact=True`` only facts scoped to precisely these axes are
        returned (used to pull one category's rate line).
        """
        out: list[Fact] = []
        for fact in self.facts:
            if exact:
                if dict(fact.scope) == dict(scope):
                    out.append(fact)
            elif all(scope.get(axis) == key for axis, key in fact.scope.items()):
                out.append(fact)
        return out

    def age_days(self, now: datetime | None = None) -> float | None:
        """Days since ``generated_at``, or None when it is absent or unparsable."""
        if not self.generated_at:
            return None
        try:
            stamp = datetime.fromisoformat(self.generated_at.replace("Z", "+00:00"))
        except ValueError:
            return None
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return ((now or datetime.now(timezone.utc)) - stamp).total_seconds() / 86400

    def stale_warning(self, now: datetime | None = None) -> str | None:
        """A one-line warning when the data is old, else None."""
        age = self.age_days(now)
        if age is not None and age > STALE_AFTER_DAYS:
            return (
                f"data.json for {self.site_id!r} is {age:.0f} days old — rates and "
                "posts may have changed; refresh it before publishing."
            )
        return None

    # ── Typed views for the existing pipeline ────────────────────────────────

    def countries(self) -> list[Country]:
        out: list[Country] = []
        for e in self.entities("country"):
            a = e.attrs
            out.append(
                Country(
                    id=e.key,
                    name=e.name,
                    code=str(a.get("code") or e.key.upper()),
                    currency_code=str(a.get("currency_code") or ""),
                    de_minimis_usd=float(a.get("de_minimis_usd") or 0),
                    description=a.get("description"),
                    meta_description=a.get("meta_description"),
                    how_duties_calculated=a.get("how_duties_calculated"),
                    example_calculation=a.get("example_calculation"),
                )
            )
        return out

    def categories(self) -> list[Category]:
        return [Category(id=e.key, name=e.name, slug=e.key) for e in self.entities("category")]

    def providers(self) -> list[Provider]:
        return [
            Provider(id=e.key, name=e.name, base_url=str(e.attrs.get("url") or ""))
            for e in self.entities("provider")
        ]


def empty_data(site_id: str = "") -> SiteData:
    """A `SiteData` with no axes, facts or posts (for sites that have none yet)."""
    return SiteData(site_id=site_id, generated_at="", axes={}, facts=(), posts=())


# ── Loading + validation ─────────────────────────────────────────────────────


def load_data(site: Site) -> SiteData:
    """Read and validate *site*'s facts file (``sites.about_file_path``)."""
    location = site.about_file_path
    how = (
        f"Generate it with: python -m app.export_data --site {site.id}"
        if site.data_source
        else "Write it by hand (see _docs/site-data.md) and set about_file_path on the site row."
    )
    if not location:
        raise DataError(f"No facts file configured for site {site.id!r}. {how}")
    try:
        text = fetch_text(location)
    except FetchError as err:
        # The row points somewhere, but there's nothing there yet — the common
        # case is simply "the exporter hasn't run yet", so repeat the same
        # guidance rather than leaving the operator to work out why.
        raise DataError(f"Cannot read {location}: {err}. {how}") from err
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as err:
        raise DataError(f"Cannot parse {location}: {err}") from err
    return parse_data(raw, site.id, source=location)


def parse_data(raw: Any, site_id: str, *, source: str = "data.json") -> SiteData:
    """Validate a parsed data.json object and turn it into a `SiteData`."""
    if not isinstance(raw, dict):
        raise DataError(f"{source}: top level must be a JSON object.")
    if raw.get("schema") != SCHEMA_VERSION:
        raise DataError(
            f"{source}: unsupported schema {raw.get('schema')!r} (expected {SCHEMA_VERSION})."
        )
    declared = raw.get("site")
    if declared and declared != site_id:
        raise DataError(f"{source}: file is for site {declared!r}, not {site_id!r}.")

    axes = _parse_axes(raw.get("axes") or {}, source)
    facts = _parse_facts(raw.get("facts") or [], axes, source)
    posts = _parse_posts(raw.get("posts") or [], source)

    data = SiteData(
        site_id=site_id,
        generated_at=str(raw.get("generated_at") or ""),
        axes=axes,
        facts=facts,
        posts=posts,
    )
    # Surface bad numeric attributes now rather than mid-run.
    try:
        data.countries()
    except (TypeError, ValueError) as err:
        raise DataError(f"{source}: a country has a non-numeric attribute ({err}).") from err
    return data


def _parse_axes(raw: Any, source: str) -> dict[str, tuple[Entity, ...]]:
    if not isinstance(raw, dict):
        raise DataError(f"{source}: 'axes' must be an object.")
    axes: dict[str, tuple[Entity, ...]] = {}
    for axis, items in raw.items():
        if not isinstance(items, list):
            raise DataError(f"{source}: axes.{axis} must be a list.")
        entities: list[Entity] = []
        seen: set[str] = set()
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                raise DataError(f"{source}: axes.{axis}[{i}] must be an object.")
            key = str(item.get("key") or "").strip()
            name = str(item.get("name") or "").strip()
            if not key or not name:
                raise DataError(f"{source}: axes.{axis}[{i}] needs a non-empty key and name.")
            if key in seen:
                raise DataError(f"{source}: axes.{axis} has duplicate key {key!r}.")
            seen.add(key)
            attrs = item.get("attrs") if isinstance(item.get("attrs"), dict) else {}
            entities.append(Entity(key=key, name=name, attrs=attrs))
        axes[axis] = tuple(entities)
    return axes


def _parse_scope(raw: Any, where: str, axes: Mapping[str, tuple[Entity, ...]] | None) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(v, str) and v for v in raw.values()):
        raise DataError(f"{where}: scope must map axis names to entity keys.")
    if axes is not None:
        for axis, key in raw.items():
            known = {e.key for e in axes.get(axis, ())}
            # Only check axes the file declares; free-form axes are allowed.
            if axis in axes and key not in known:
                raise DataError(f"{where}: unknown {axis} key {key!r}.")
    return dict(raw)


def _parse_facts(
    raw: Any, axes: Mapping[str, tuple[Entity, ...]], source: str
) -> tuple[Fact, ...]:
    if not isinstance(raw, list):
        raise DataError(f"{source}: 'facts' must be a list.")
    facts: list[Fact] = []
    for i, item in enumerate(raw):
        where = f"{source}: facts[{i}]"
        if not isinstance(item, dict):
            raise DataError(f"{where} must be an object.")
        text = str(item.get("text") or "").strip()
        if not text:
            raise DataError(f"{where} needs non-empty text.")
        facts.append(
            Fact(
                scope=_parse_scope(item.get("scope"), where, axes),
                label=str(item.get("label") or "").strip(),
                text=text,
                source=str(item.get("source") or "").strip(),
                updated=str(item.get("updated") or "").strip(),
            )
        )
    return tuple(facts)


def _parse_posts(raw: Any, source: str) -> tuple[PostRef, ...]:
    if not isinstance(raw, list):
        raise DataError(f"{source}: 'posts' must be a list.")
    posts: list[PostRef] = []
    for i, item in enumerate(raw):
        where = f"{source}: posts[{i}]"
        if not isinstance(item, dict):
            raise DataError(f"{where} must be an object.")
        slug = str(item.get("slug") or "").strip()
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not (slug and title and url):
            raise DataError(f"{where} needs a slug, title and url.")
        posts.append(
            PostRef(
                slug=slug,
                title=title,
                url=url,
                scope=_parse_scope(item.get("scope"), where, None),
                published_at=str(item.get("published_at") or "").strip(),
            )
        )
    # Newest first, so "related posts" picks the most recent.
    posts.sort(key=lambda p: p.published_at, reverse=True)
    return tuple(posts)
