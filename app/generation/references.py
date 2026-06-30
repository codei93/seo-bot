"""Loads the brand-voice reference files and exposes distilled rules.

The `references/*.md` files are the brand's writing guardrails (voice, banned
words, the "AI tells" checklist, brand facts, a story/opinion bank, and the
external-link allow-list). They are written for humans, but the prompt is built
for a *weak* model on a tight token budget — so this module never dumps a whole
file into a prompt. It parses each file once and exposes short, char-capped
accessors that return exactly the distilled rule strings the prompts need.

Pure file I/O + string parsing, no network: every accessor is offline-testable.
Point `Refs` at a fixture directory in tests; production uses the default
`seo-bot/references/` dir.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from ..models import Link

# Default references dir: seo-bot/references/ (three parents up from this file:
# app/generation/references.py -> app/generation -> app -> seo-bot).
_DEFAULT_DIR = Path(__file__).resolve().parents[2] / "references"

# Hard cap per accessor so prompt growth stays bounded on a small model.
_CAP = 600


def _read(dir_path: Path, name: str) -> str:
    """Read one reference file, or '' if it's missing (degrade, don't crash)."""
    try:
        return (dir_path / name).read_text(encoding="utf-8")
    except OSError:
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

    def __init__(self, dir_path: Path | str | None = None):
        self.dir = Path(dir_path) if dir_path else _DEFAULT_DIR
        self._cache: dict[str, str] = {}

    def _file(self, name: str) -> str:
        if name not in self._cache:
            self._cache[name] = _read(self.dir, name)
        return self._cache[name]

    # ── Voice ────────────────────────────────────────────────────────────────

    def banned_words(self) -> list[str]:
        """The 'Words never used' list, flattened to lowercase phrases."""
        body = _section(self._file("voice.md"), "Words never used")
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
        body = _section(self._file("voice.md"), "Tells that it's AI-written (delete on sight)")
        if not body:
            body = _section(self._file("voice.md"), "Tells that it's AI-written")
        # Collapse bullets into a compact one-paragraph reminder.
        bullets = [b.strip("-* ").strip() for b in body.splitlines() if b.strip().startswith(("-", "*"))]
        return _cap("; ".join(bullets))

    def voice_rules(self) -> str:
        """Compact tone + formatting rules for the system prompt."""
        tone = _section(self._file("voice.md"), "Tone rules")
        fmt = _section(self._file("voice.md"), "Formatting rules")
        bullets = []
        for body in (tone, fmt):
            bullets += [b.strip("-* ").strip() for b in body.splitlines() if b.strip().startswith(("-", "*"))]
        return _cap("; ".join(bullets))

    def humour_rules(self) -> str:
        """The deadpan/restraint rules, capped."""
        body = _section(self._file("humour.md"), "Rules")
        bullets = [b.strip("-* ").strip() for b in body.splitlines() if b.strip().startswith(("-", "*"))]
        return _cap("; ".join(bullets), 300)

    # ── Brand facts ──────────────────────────────────────────────────────────

    def brand_facts(self) -> str:
        """Distilled brand facts (what DutyPricing is + the landed-cost formula)."""
        what = _section(self._file("stats.md"), "What DutyPricing is")
        formula = _section(self._file("stats.md"), "The landed-cost formula")
        parts = []
        if what:
            parts.append(_cap(what, 250))
        if formula:
            parts.append("Landed-cost order: " + _cap(formula, 350))
        return "\n".join(parts)

    # ── Story / opinion picks ────────────────────────────────────────────────

    def _picks(self, name: str) -> list[tuple[str, str]]:
        """Return [(heading, body)] for each `## section` in a reference file."""
        text = self._file(name)
        out: list[tuple[str, str]] = []
        for m in re.finditer(r"^##\s+(.+?)\s*$(.*?)(?=^##\s|\Z)", text, re.MULTILINE | re.DOTALL):
            heading = m.group(1).strip()
            body = m.group(2).strip()
            if body:
                out.append((heading, body))
        return out

    def _pick_topical(self, name: str, *terms: str) -> str | None:
        """Pick the section whose text best matches the given terms, else the first.

        Deterministic (no RNG): scores sections by term-overlap and returns the
        highest; ties break on document order. Returns None when the file is empty.
        """
        picks = self._picks(name)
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
        return self._pick_topical("stories.md", *terms)

    def pick_opinion(self, *terms: str) -> str | None:
        """One topical opinion (heading + capped body)."""
        return self._pick_topical("opinions.md", *terms)

    # ── External-link allow-list ─────────────────────────────────────────────

    def pick_sources(self, country_name: str = "", country_code: str = "", limit: int = 3) -> list[Link]:
        """Return up to `limit` external links: country-specific first, then global.

        Matches a `## <Country>` section by name or `(CODE)`, prepends those
        links, then fills from `## Global`. Every returned URL is on the
        allow-list — the only external URLs the bot may emit.
        """
        text = self._file("sources.md")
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


@lru_cache(maxsize=4)
def default_refs() -> Refs:
    """Shared `Refs` over the default references dir (cached for the process)."""
    return Refs()
