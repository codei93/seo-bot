"""Post-write quality checks + the auto-fix nudge.

Everything `writer.generate_draft` checks today is *structural* — valid JSON,
the hard fields present, enough FAQs, the required keywords present somewhere
in the body. None of that checks whether the finished article is actually
*good*: on-topic in its Quick answer, free of invented numbers, not thin next
to what it's trying to outrank, not using a word the site's voice forbids.

`evaluate` runs those checks against an already-structurally-valid `Draft` and
returns a tuple of plain-English issues (empty = clean). `writer.generate_draft`
feeds any issues back to the model as one more turn in the same conversation —
the same pattern it already uses for a FAQ shortfall or a missing keyword — and
re-checks the revised draft. A fix that fails to parse, or still has issues
after `MAX_FIX_ATTEMPTS` rounds, is not fatal: the caller keeps the best draft
it has and reports what's still wrong, the same soft-degrade stance as every
other check in this pipeline.
"""

from __future__ import annotations

import re
from typing import Iterable

from ..models import Draft, LinkContext
from ..sites import Site
from .references import Refs

# How many extra revision turns a draft gets to clear its own quality issues,
# on top of the structural retries generate_draft already does. Small on
# purpose: each round is a full model call, and a draft that's still off after
# this many tries is more likely a research/grounding problem than a wording one.
MAX_FIX_ATTEMPTS = 2

# Length is soft either way, but a thin article is the bigger ranking risk
# than an over-long one, so the floor is tighter than the ceiling.
_LENGTH_MIN_RATIO = 0.8
_LENGTH_MAX_RATIO = 1.5

# Meta description target: roughly 120-155 characters, with the main hook and
# keyword front-loaded in the first ~110 so mobile search snippets don't cut it.
_META_MIN_CHARS = 120
_META_MAX_CHARS = 155
_META_FRONTLOAD_CHARS = 110

_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _words(text: str) -> int:
    return len(text.split())


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def _contains_whole_word(haystack: str, word: str) -> bool:
    return re.search(rf"\b{re.escape(word)}\b", haystack, re.IGNORECASE) is not None


def check_keyword_in_quick_answer(tldr: str, keyword: str) -> str | None:
    """The target keyword must appear in the leading Quick answer paragraph."""
    if keyword and _normalize(keyword) not in _normalize(tldr):
        return (
            f"The target keyword {keyword!r} does not appear in the Quick answer "
            "(tldr) paragraph."
        )
    return None


def check_meta_description(meta_description: str, keyword: str) -> list[str]:
    """Advisory checks for meta-description length and mobile front-loading."""
    issues: list[str] = []
    length = len(meta_description.strip())
    if not (_META_MIN_CHARS <= length <= _META_MAX_CHARS):
        issues.append(
            f"Meta description should be {_META_MIN_CHARS}-{_META_MAX_CHARS} "
            f"characters (currently {length})."
        )
    if keyword:
        front = meta_description.strip()[:_META_FRONTLOAD_CHARS]
        if _normalize(keyword) not in _normalize(front):
            issues.append(
                f"Meta description should front-load the target keyword {keyword!r} "
                f"within the first ~{_META_FRONTLOAD_CHARS} characters so mobile "
                "search results do not cut it off."
            )
    return issues


def check_banned_words(content: str, refs: Refs) -> list[str]:
    """Any word on the site's own banned-word list, found verbatim in the body."""
    found = [w for w in refs.banned_words() if w and _contains_whole_word(content, w)]
    if not found:
        return []
    return [f"Contains banned word(s): {', '.join(found)}."]


def check_length(content: str, word_count_target: int) -> str | None:
    """Flag a body well outside the researched target length.

    A short article is the bigger risk (it reads thin next to what it's
    competing with), so the floor is tighter than the ceiling.
    """
    words = _words(content)
    low = int(word_count_target * _LENGTH_MIN_RATIO)
    high = int(word_count_target * _LENGTH_MAX_RATIO)
    if words < low:
        return f"Body is {words:,} words, below the {low:,}-word floor for this topic."
    if words > high:
        return f"Body is {words:,} words, above the {high:,}-word ceiling for this topic."
    return None


def check_links(content: str, link_ctx: LinkContext, base_url: str) -> list[str]:
    """Flag internal/external link counts below the brief's soft minimums."""
    from .links import MIN_EXTERNAL, MIN_INTERNAL, count_links

    n_int, n_ext = count_links(content, link_ctx.allowed_urls(), base_url)
    issues = []
    if n_int < MIN_INTERNAL:
        issues.append(f"Only {n_int} internal link(s); aim for at least {MIN_INTERNAL}.")
    if n_ext < MIN_EXTERNAL:
        issues.append(f"Only {n_ext} external link(s); aim for at least {MIN_EXTERNAL}.")
    return issues


def check_grounded_numbers(
    content: str, rate_lines: Iterable[str], charge_names: Iterable[str]
) -> list[str]:
    """Flag a charge percentage in the body that isn't one of the supplied facts.

    Only runs when *rate_lines* is non-empty (a country+category post with real
    figures to quote) — without supplied facts there's nothing to check against,
    and the prompt itself already forbids stating any figure in that case.

    A heuristic, not a parser: only percentages in a sentence that also mentions
    one of the site's own charge names (`site.vocab.charge_names` — "duty",
    "VAT", ...) are checked, so an unrelated percentage ("covers 100% of what
    you need") is never flagged.
    """
    rate_lines = list(rate_lines)
    if not rate_lines:
        return []
    supplied = {m.group(1) for line in rate_lines for m in _PERCENT.finditer(line)}
    charges = [c for c in charge_names if c]
    if not charges:
        return []

    issues: list[str] = []
    for sentence in _SENTENCE_SPLIT.split(content):
        if not any(_contains_whole_word(sentence, c) for c in charges):
            continue
        for m in _PERCENT.finditer(sentence):
            if m.group(1) not in supplied:
                issues.append(
                    f"States {m.group(0)} for a charge, which isn't one of the supplied "
                    f"rates — possible invented figure: {sentence.strip()[:140]!r}"
                )
    return issues


def evaluate(
    draft: Draft,
    *,
    keyword: str,
    refs: Refs,
    site: Site,
    link_ctx: LinkContext,
    word_count_target: int,
    rate_lines: Iterable[str] = (),
) -> tuple[str, ...]:
    """Run every quality check against *draft* and return the issues found."""
    issues: list[str] = []

    quick_issue = check_keyword_in_quick_answer(draft.tldr, keyword)
    if quick_issue:
        issues.append(quick_issue)
    issues.extend(check_meta_description(draft.meta_description, keyword))

    issues += check_banned_words(draft.content, refs)

    length_issue = check_length(draft.content, word_count_target)
    if length_issue:
        issues.append(length_issue)

    issues += check_links(draft.content, link_ctx, site.base_url)
    issues += check_grounded_numbers(draft.content, rate_lines, site.vocab.charge_names)

    return tuple(issues)


def fix_nudge(issues: tuple[str, ...]) -> str:
    """The follow-up prompt turn asking the model to fix *issues* and resend."""
    listed = "\n".join(f"- {i}" for i in issues)
    return (
        "That draft has the following problem(s) a reviewer would reject it for:\n"
        f"{listed}\n\n"
        "Rewrite the article to fix every one of them. Keep everything else that "
        "already works. Return the SAME JSON object, in the same ```json fenced "
        "block, with every key again — not just the parts you changed."
    )
