"""Loads the brand-voice reference files and exposes distilled rules.

A site's reference files — voice, banned words, the "AI tells" checklist,
brand facts, a story/opinion bank, and the external-link allow-list — are its
writing guardrails. Each one is a manually prepared ``.md`` file, located by
one row in the `site_references` database table per (site, kind); `Site.reference_paths`
is that lookup already resolved to ``{kind: path_or_url}`` (see `app/sites.py`).
These files are written for humans, but the prompt is built for a *weak* model
on a tight token budget — so this module never dumps a whole file into a
prompt. It parses each file once and exposes short, char-capped accessors that
return exactly the distilled rule strings the prompts need.

Every accessor is offline-testable: construct a `Refs` with a plain
``{kind: path}`` dict (a fixture directory's files, in tests) instead of going
through the database. `refs_for(site)` is what the pipeline actually calls —
it resolves each file via `app/remote_file.py` (local path or http(s) URL) and
caches the result for the process. A reference kind with no row, or whose file
can't be fetched, degrades to "" rather than crashing — a site that hasn't set
up every reference yet still writes, just without that one's rules.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Mapping

from ..models import Link
from ..remote_file import FetchError, fetch_text
from ..sites import Site

# Hard cap per accessor so prompt growth stays bounded on a small model.
_CAP = 600


def _read(locations: Mapping[str, str], kind: str) -> str:
    """Read one reference file by kind, or '' if missing/unreadable (degrade, don't crash)."""
    location = locations.get(kind, "")
    try:
        return fetch_text(location)
    except FetchError:
        return ""


def _section(text: str, heading: str) -> str:
    """Return the body under a `## heading` (case-insensitive), up to the next `##`."""
    pattern = re.compile(
        rf"^##\s+{re.escape(heading)}\s*$(.*?)(?=^##\s|\Z)",
        re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    m = pattern.search(text)
    return m.group(1).strip() if m else ""


def _cap(s: str, limit: int = _CAP) -> str:
    """Trim to `limit` chars on a word boundary so injected rules stay small."""
    s = s.strip()
    if len(s) <= limit:
        return s
    return s[:limit].rsplit(" ", 1)[0].rstrip() + " …"


_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")


class Refs:
    """Distilled accessors over the reference markdown files.

    Construct once per run (or inject a fixture-backed instance in tests). All
    methods return short strings/lists safe to drop straight into a prompt.
    """

    def __init__(self, locations: Mapping[str, str]):
        self.locations = dict(locations)
        self._cache: dict[str, str] = {}

    def _file(self, kind: str) -> str:
        if kind not in self._cache:
            self._cache[kind] = _read(self.locations, kind)
        return self._cache[kind]

    # ── Voice ────────────────────────────────────────────────────────────────

    def banned_words(self) -> list[str]:
        """The 'Words never used' list, flattened to lowercase phrases."""
        body = _section(self._file("voice"), "Words never used")
        if not body:
            return []
        # The list is comma/newline separated prose; split on commas and newlines.
        raw = re.split(r"[,\n]", body)
        words: list[str] = []
        for w in raw:
            w = re.sub(r"[.;:]", "", w).strip().lower()
            # Drop sentence-y fragments (keep short banned words/phrases only).
            if w and len(w) <= 40 and not w.startswith("no ") and "never" not in w:
                words.append(w)
        return words

    def ai_tells(self) -> str:
        """The 'Tells that it's AI-written' checklist, condensed and capped."""
        body = _section(self._file("voice"), "Tells that it's AI-written (delete on sight)")
        if not body:
            body = _section(self._file("voice"), "Tells that it's AI-written")
        # Collapse bullets into a compact one-paragraph reminder.
        bullets = [b.strip("-* ").strip() for b in body.splitlines() if b.strip().startswith(("-", "*"))]
        return _cap("; ".join(bullets))

    def voice_rules(self) -> str:
        """Compact tone + formatting rules for the system prompt."""
        tone = _section(self._file("voice"), "Tone rules")
        fmt = _section(self._file("voice"), "Formatting rules")
        bullets = []
        for body in (tone, fmt):
            bullets += [b.strip("-* ").strip() for b in body.splitlines() if b.strip().startswith(("-", "*"))]
        return _cap("; ".join(bullets))

    def humour_rules(self) -> str:
        """The deadpan/restraint rules, capped."""
        body = _section(self._file("humour"), "Rules")
        bullets = [b.strip("-* ").strip() for b in body.splitlines() if b.strip().startswith(("-", "*"))]
        return _cap("; ".join(bullets), 300)

    # ── Brand facts ──────────────────────────────────────────────────────────

    def brand_facts(self) -> str:
        """Distilled brand facts from `stats.md`: "About the site" + "Key facts"."""
        what = _section(self._file("stats"), "About the site")
        key_facts = _section(self._file("stats"), "Key facts")
        parts = []
        if what:
            parts.append(_cap(what, 250))
        if key_facts:
            parts.append("Key facts: " + _cap(key_facts, 350))
        return "\n".join(parts)

    # ── Story / opinion picks ────────────────────────────────────────────────

    def _picks(self, kind: str) -> list[tuple[str, str]]:
        """Return [(heading, body)] for each `## section` in a reference file."""
        text = self._file(kind)
        out: list[tuple[str, str]] = []
        for m in re.finditer(r"^##\s+(.+?)\s*$(.*?)(?=^##\s|\Z)", text, re.MULTILINE | re.DOTALL):
            heading = m.group(1).strip()
            body = m.group(2).strip()
            if body:
                out.append((heading, body))
        return out

    def _pick_topical(self, kind: str, *terms: str) -> str | None:
        """Pick the section whose text best matches the given terms, else the first.

        Deterministic (no RNG): scores sections by term-overlap and returns the
        highest; ties break on document order. Returns None when the file is empty.
        """
        picks = self._picks(kind)
        if not picks:
            return None
        term_set = {t.lower() for t in terms if t}
        best_idx, best_score = 0, -1
        for i, (heading, body) in enumerate(picks):
            hay = (heading + " " + body).lower()
            score = sum(1 for t in term_set if t in hay)
            if score > best_score:
                best_idx, best_score = i, score
        heading, body = picks[best_idx]
        return _cap(f"{heading}: {body}")

    def pick_story(self, *terms: str) -> str | None:
        """One topical anecdote bone (heading + capped body)."""
        return self._pick_topical("stories", *terms)

    def pick_opinion(self, *terms: str) -> str | None:
        """One topical opinion (heading + capped body)."""
        return self._pick_topical("opinions", *terms)

    # ── External-link allow-list ─────────────────────────────────────────────

    def pick_sources(self, country_name: str = "", country_code: str = "", limit: int = 3) -> list[Link]:
        """Return up to `limit` external links: country-specific first, then global.

        Matches a `## <Country>` section by name or `(CODE)`, prepends those
        links, then fills from `## Global`. Every returned URL is on the
        allow-list — the only external URLs the bot may emit.
        """
        text = self._file("sources")
        country_links: list[Link] = []
        global_links: list[Link] = []

        for m in re.finditer(r"^##\s+(.+?)\s*$(.*?)(?=^##\s|\Z)", text, re.MULTILINE | re.DOTALL):
            heading, body = m.group(1).strip(), m.group(2)
            links = [
                Link(url=url, suggested_anchor=anchor, external=True)
                for anchor, url in _MD_LINK.findall(body)
            ]
            head_l = heading.lower()
            if head_l == "global":
                global_links += links
            elif (country_name and country_name.lower() in head_l) or (
                country_code and f"({country_code.lower()})" in head_l
            ):
                country_links += links

        combined = country_links + global_links
        return combined[:limit]


@lru_cache(maxsize=8)
def _refs_for_locations(locations: tuple[tuple[str, str], ...]) -> Refs:
    return Refs(dict(locations))


def refs_for(site: Site) -> Refs:
    """Shared `Refs` over *site*'s reference files (cached for the process)."""
    return _refs_for_locations(tuple(sorted(site.reference_paths.items())))
