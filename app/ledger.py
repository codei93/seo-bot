"""Per-site record of used keywords — the gate that runs before anything else.

Every keyword a site has ever published under is recorded in the ``keywords``
table of the bot's own database (`app/store.py`) and checked **before any
generation work starts**: no cluster, no research, no model call, no site
request. If the keyword — or any of its secondary keywords — was already used
on this site, the target is rejected outright with a clear message naming
what it collided with.

**Secondary keywords share the same "used" pool as primary keywords.** The
table is one row per keyword regardless of which role it played, linked by a
real foreign key rather than a packed list or a duplicated text column:

    id  site_slug     keyword                  kind       parent_keyword_id  post_url              published_at
    1   dutypricing   kenya electronics duty    primary    NULL               https://.../x         2026-12-01
    2   dutypricing   electronics vat kenya     secondary  1                  https://.../x         2026-12-01

That shape is what makes the check both correct and cheap: "has this exact
phrase been used, in any role, on any past post" is one indexed lookup against
``(site_slug, keyword_normalized)``, with no per-row parsing of a packed list.
It also means a future primary keyword can't collide with a phrase that was
only ever used as someone else's secondary keyword, and vice versa — the two
are not separate namespaces. A unique constraint on that same pair means two
concurrent runs racing on the same keyword fail safely at the database rather
than silently double-writing it, which a flat file could never guarantee.

A keyword only ever gets recorded **after** the site's API has confirmed the
post was saved (see `main.py`): a rejected, failed, or dry-run attempt never
marks anything as used, so it stays free to retry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from . import store
from .generation.keywords import normalize


class LedgerError(RuntimeError):
    """Raised when the keyword ledger cannot be read or written."""


@dataclass(frozen=True)
class LedgerEntry:
    """One used keyword, as recorded in the database."""

    keyword: str            # original text, as first submitted
    kind: str                # "primary" | "secondary"
    primary_keyword: str     # the post this keyword belongs to; "" for a primary row
    post_url: str
    published_at: str        # ISO date the post was sent


@dataclass(frozen=True)
class Conflict:
    """One requested keyword that is already used on this site."""

    requested: str           # the keyword/secondary keyword from the new request
    requested_kind: str      # "primary" | "secondary" — its role in the NEW request
    matched: LedgerEntry      # the existing entry it collides with

    def __str__(self) -> str:
        if self.matched.kind == "primary":
            was = "a published post's primary keyword"
        else:
            was = f"a secondary keyword of {self.matched.primary_keyword!r}"
        when = f" on {self.matched.published_at}" if self.matched.published_at else ""
        where = f" ({self.matched.post_url})" if self.matched.post_url else ""
        return f"{self.requested!r} was already used as {was}{when}{where}"


class KeywordLedger:
    """A live view over one site's rows in the ``keywords`` table.

    Unlike the earlier file-backed version, there is no in-process cache to
    keep in sync: every `conflicts()` call reads the database directly, so two
    targets in the same run (or two separate bot processes) see each other's
    `record()`s immediately and correctly — the database is the single source
    of truth, not this object.
    """

    def __init__(self, engine: Engine, site_slug: str):
        self.engine = engine
        self.site_slug = site_slug

    def conflicts(self, keyword: str, secondary_keywords: Iterable[str] = ()) -> list[Conflict]:
        """Every requested phrase (primary + secondary) already used on this site.

        Checked together as one candidate set: a primary keyword that collides
        with a *past post's secondary* keyword is still a conflict, and so is a
        new secondary keyword that collides with a past post's primary. Phrases
        repeated within the same request (e.g. the same text given as both
        primary and secondary by mistake) are not conflicts with each other —
        only with history.
        """
        candidates: list[tuple[str, str]] = [("primary", keyword)]
        candidates += [("secondary", s) for s in secondary_keywords]

        found: list[Conflict] = []
        seen: set[str] = set()
        try:
            with self.engine.connect() as conn:
                for kind, text in candidates:
                    norm = normalize(text)
                    if not norm or norm in seen:
                        continue
                    seen.add(norm)
                    row = conn.execute(
                        sa.select(store.keywords).where(
                            store.keywords.c.site_slug == self.site_slug,
                            store.keywords.c.keyword_normalized == norm,
                        )
                    ).mappings().first()
                    if row is not None:
                        found.append(Conflict(requested=text, requested_kind=kind, matched=self._entry(conn, row)))
        except sa.exc.SQLAlchemyError as err:
            raise LedgerError(f"Could not check the keyword ledger for {self.site_slug!r}: {err}") from err
        return found

    def _entry(self, conn: sa.Connection, row) -> LedgerEntry:
        """Build a `LedgerEntry` from a `keywords` row, resolving its parent's text."""
        primary_keyword = ""
        if row["kind"] == "secondary" and row["parent_keyword_id"] is not None:
            primary_keyword = conn.execute(
                sa.select(store.keywords.c.keyword).where(store.keywords.c.id == row["parent_keyword_id"])
            ).scalar() or ""
        return LedgerEntry(
            keyword=row["keyword"], kind=row["kind"], primary_keyword=primary_keyword,
            post_url=row["post_url"] or "", published_at=row["published_at"] or "",
        )

    def record(
        self,
        keyword: str,
        secondary_keywords: Iterable[str],
        post_url: str,
        *,
        published_at: str = "",
    ) -> None:
        """Insert *keyword* and its secondary keywords as now used.

        Call only once the site's API has actually confirmed the post was
        saved. All rows are inserted in one transaction, so a crash partway
        through never leaves a primary keyword recorded with some of its
        secondary keywords missing.
        """
        published_at = published_at or date.today().isoformat()
        norm_primary = normalize(keyword)
        seen = {norm_primary} if norm_primary else set()
        try:
            with self.engine.begin() as conn:
                result = conn.execute(
                    sa.insert(store.keywords).values(
                        site_slug=self.site_slug, keyword=keyword, keyword_normalized=norm_primary,
                        kind="primary", parent_keyword_id=None,
                        post_url=post_url, published_at=published_at,
                    )
                )
                primary_id = result.inserted_primary_key[0]

                rows = []
                for s in secondary_keywords:
                    norm = normalize(s)
                    if not norm or norm in seen:
                        continue
                    seen.add(norm)
                    rows.append({
                        "site_slug": self.site_slug, "keyword": s, "keyword_normalized": norm,
                        "kind": "secondary", "parent_keyword_id": primary_id,
                        "post_url": post_url, "published_at": published_at,
                    })
                if rows:
                    conn.execute(sa.insert(store.keywords), rows)
        except sa.exc.SQLAlchemyError as err:
            raise LedgerError(f"Could not record keyword {keyword!r} for {self.site_slug!r}: {err}") from err

    def __len__(self) -> int:
        with self.engine.connect() as conn:
            return conn.execute(
                sa.select(sa.func.count())
                .select_from(store.keywords)
                .where(store.keywords.c.site_slug == self.site_slug)
            ).scalar_one()


def load_ledger(engine: Engine, site_slug: str) -> KeywordLedger:
    """A `KeywordLedger` over *site_slug*'s rows. Cheap — no I/O happens here."""
    return KeywordLedger(engine, site_slug)
