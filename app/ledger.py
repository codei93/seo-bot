"""Per-site record of used keywords — the gate that runs before anything else.

Every keyword a site has ever published under is recorded here, in
``sites/<id>/keywords.csv``, and checked **before any generation work starts**:
no cluster, no research, no model call, no site request. If the keyword — or
any of its secondary keywords — was already used on this site, the target is
rejected outright with a clear message naming what it collided with.

**Secondary keywords share the same "used" pool as primary keywords.** The
file is one flat table, one row per keyword regardless of which role it
played, rather than a comma-packed list tucked inside a primary keyword's row:

    keyword,kind,primary_keyword,post_url,published_at
    kenya electronics duty,primary,,https://dutypricing.com/en/blog/x,2026-12-01
    electronics vat kenya,secondary,kenya electronics duty,https://dutypricing.com/en/blog/x,2026-12-01

That shape is what makes the check correct and cheap: looking up "has this
exact phrase been used, in any role, on any past post" is one dictionary
lookup against one normalised column, with no per-row parsing of a packed
list. It also means a future primary keyword can't collide with a phrase that
was only ever used as someone else's secondary keyword, and vice versa — the
two are not separate namespaces.

A keyword only ever gets recorded **after** the site's API has confirmed the
post was saved (see `main.py`): a rejected, failed, or dry-run attempt never
marks anything as used, so it stays free to retry.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable

from .generation.keywords import normalize

_FIELDS = ("keyword", "kind", "primary_keyword", "post_url", "published_at")


class LedgerError(RuntimeError):
    """Raised when a site's keywords.csv exists but is malformed."""


@dataclass(frozen=True)
class LedgerEntry:
    """One used keyword, as recorded on disk."""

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
    """All keywords used on one site, loaded once and updated as the run proceeds.

    Keeping one instance alive across an entire run (rather than re-reading the
    file per keyword) is what makes two keywords given in the *same* invocation
    correctly conflict with each other too: `record` updates this instance
    immediately, before the next target is checked.
    """

    def __init__(self, path: Path, entries: tuple[LedgerEntry, ...] = ()):
        self.path = path
        self._entries: list[LedgerEntry] = list(entries)
        self._by_norm: dict[str, LedgerEntry] = {
            normalize(e.keyword): e for e in entries
        }

    def conflicts(self, keyword: str, secondary_keywords: Iterable[str] = ()) -> list[Conflict]:
        """Every requested phrase (primary + secondary) already used on this site.

        Checked together as one candidate set: a primary keyword that collides
        with a *past post's secondary* keyword is still a conflict, and so is a
        new secondary keyword that collides with a past post's primary. Phrases
        repeated within the same request (e.g. the same text given as both
        primary and secondary by mistake) are not conflicts with each other —
        only with history.
        """
        found: list[Conflict] = []
        seen_this_request: set[str] = set()
        candidates: list[tuple[str, str]] = [("primary", keyword)]
        candidates += [("secondary", s) for s in secondary_keywords]
        for kind, text in candidates:
            norm = normalize(text)
            if not norm or norm in seen_this_request:
                continue
            seen_this_request.add(norm)
            existing = self._by_norm.get(norm)
            if existing is not None:
                found.append(Conflict(requested=text, requested_kind=kind, matched=existing))
        return found

    def record(
        self,
        keyword: str,
        secondary_keywords: Iterable[str],
        post_url: str,
        *,
        published_at: str = "",
    ) -> None:
        """Append *keyword* and its secondary keywords as now used.

        Call only once the site's API has actually confirmed the post was
        saved. Updates this instance immediately (so the very next target in
        the same run sees it) and appends the new rows to the CSV on disk.
        """
        published_at = published_at or date.today().isoformat()
        new_entries: list[LedgerEntry] = []
        seen = {normalize(keyword)} if normalize(keyword) else set()
        new_entries.append(
            LedgerEntry(keyword=keyword, kind="primary", primary_keyword="",
                        post_url=post_url, published_at=published_at)
        )
        for s in secondary_keywords:
            norm = normalize(s)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            new_entries.append(
                LedgerEntry(keyword=s, kind="secondary", primary_keyword=keyword,
                            post_url=post_url, published_at=published_at)
            )

        self._entries.extend(new_entries)
        for e in new_entries:
            self._by_norm[normalize(e.keyword)] = e
        _append(self.path, new_entries)

    def __len__(self) -> int:
        return len(self._entries)


def load_ledger(path: Path) -> KeywordLedger:
    """Load a site's keyword history, or start empty if it has none yet."""
    if not path.is_file():
        return KeywordLedger(path, ())
    try:
        with path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except OSError as err:
        raise LedgerError(f"Cannot read {path}: {err}") from err

    entries: list[LedgerEntry] = []
    for i, row in enumerate(rows):
        missing = [f for f in _FIELDS if f not in row]
        if missing:
            raise LedgerError(f"{path}: row {i + 2} is missing column(s): {', '.join(missing)}.")
        if not row["keyword"].strip():
            raise LedgerError(f"{path}: row {i + 2} has an empty keyword.")
        if row["kind"] not in ("primary", "secondary"):
            raise LedgerError(f"{path}: row {i + 2} has an invalid kind {row['kind']!r}.")
        entries.append(LedgerEntry(**{k: row[k] for k in _FIELDS}))
    return KeywordLedger(path, tuple(entries))


def _append(path: Path, entries: list[LedgerEntry]) -> None:
    """Append *entries* to the CSV, writing the header first if the file is new."""
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.is_file() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_FIELDS)
        if is_new:
            writer.writeheader()
        for e in entries:
            writer.writerow({
                "keyword": e.keyword, "kind": e.kind, "primary_keyword": e.primary_keyword,
                "post_url": e.post_url, "published_at": e.published_at,
            })
