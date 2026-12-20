"""Offline tests for post-write quality checks (`app/generation/quality.py`).

Each check is pinned individually, then `evaluate` is exercised end to end
with a clean and a multi-issue draft.
"""

from app.generation import quality
from app.generation.references import Refs
from app.models import Draft, Link, LinkContext
from helpers import FIXTURES, fixture_ref_locations, make_site

_REFS = Refs(fixture_ref_locations())  # banned: unlock, leverage, seamless, world-class, synergy
_SITE = make_site()  # vocab defaults: charge_names = ("duty", "VAT", "excise", "levy")

_GOOD_LINKS = LinkContext(
    internal=(
        Link(url="https://dutypricing.com/en", suggested_anchor="home"),
        Link(url="https://dutypricing.com/en/blog", suggested_anchor="blog"),
        Link(url="https://dutypricing.com/en/ke", suggested_anchor="kenya"),
    ),
    external=(
        Link(url="https://www.kra.go.ke", suggested_anchor="KRA"),
        Link(url="https://www.wto.org", suggested_anchor="WTO"),
    ),
)


def _body(words: int, *, title_in_lead: bool = True, links: LinkContext = _GOOD_LINKS) -> str:
    lead = "Import Duty on Electronics in Kenya is explained below. " if title_in_lead else "Here is the guide. "
    link_md = " ".join(f"[{l.suggested_anchor}]({l.url})" for l in (*links.internal, *links.external))
    filler = " ".join(["word"] * max(words - len((lead + link_md).split()), 0))
    return lead + link_md + " " + filler


def _draft(content: str, title: str = "Import Duty on Electronics in Kenya") -> Draft:
    return Draft(
        title=title, meta_description="m", content=content, category="Electronics",
        image_query="q", faqs=({"question": "Q?", "answer": "A."},),
    )


# ── check_title_in_lead ───────────────────────────────────────────────────────


def test_title_in_lead_passes_when_present():
    assert quality.check_title_in_lead(_body(1000), "Import Duty on Electronics in Kenya") is None


def test_title_in_lead_fails_when_absent():
    issue = quality.check_title_in_lead(_body(1000, title_in_lead=False), "Import Duty on Electronics in Kenya")
    assert issue is not None and "opening" in issue


def test_title_in_lead_is_case_and_whitespace_insensitive():
    content = "IMPORT   duty on electronics in kenya is covered here. " + "word " * 900
    assert quality.check_title_in_lead(content, "Import Duty on Electronics in Kenya") is None


def test_title_in_lead_only_checks_the_opening():
    """A title buried at word 500 doesn't count as 'the opening'."""
    content = "Unrelated opener. " + "filler " * 490 + "Import Duty on Electronics in Kenya."
    assert quality.check_title_in_lead(content, "Import Duty on Electronics in Kenya") is not None


# ── check_banned_words ────────────────────────────────────────────────────────


def test_banned_words_none_found():
    assert quality.check_banned_words("A normal, honest sentence.", _REFS) == []


def test_banned_words_flags_each_hit():
    issues = quality.check_banned_words("This will unlock seamless results.", _REFS)
    assert len(issues) == 1
    assert "unlock" in issues[0] and "seamless" in issues[0]


def test_banned_words_is_whole_word_only():
    """'unlocking' must not falsely trip the 'unlock' ban."""
    assert quality.check_banned_words("We are unlocking new markets.", _REFS) == []


# ── check_length ──────────────────────────────────────────────────────────────


def test_length_within_range_passes():
    assert quality.check_length(_body(1200), 1200) is None


def test_length_too_short_is_flagged():
    issue = quality.check_length(_body(100), 1200)
    assert issue is not None and "floor" in issue


def test_length_too_long_is_flagged():
    issue = quality.check_length(_body(2500), 1200)
    assert issue is not None and "ceiling" in issue


def test_length_floor_is_tighter_than_ceiling():
    """80% of target is the floor; 150% is the ceiling — not symmetric."""
    assert quality.check_length(_body(int(1200 * 0.85)), 1200) is None
    assert quality.check_length(_body(int(1200 * 0.75)), 1200) is not None
    assert quality.check_length(_body(int(1200 * 1.4)), 1200) is None
    assert quality.check_length(_body(int(1200 * 1.6)), 1200) is not None


# ── check_links ────────────────────────────────────────────────────────────────


def test_links_sufficient_passes():
    content = _body(1200)
    assert quality.check_links(content, _GOOD_LINKS, "https://dutypricing.com/en") == []


def test_links_insufficient_is_flagged():
    thin = LinkContext(
        internal=(Link(url="https://dutypricing.com/en", suggested_anchor="home"),),
        external=(),
    )
    content = "[home](https://dutypricing.com/en) " + "word " * 1000
    issues = quality.check_links(content, thin, "https://dutypricing.com/en")
    assert len(issues) == 2
    assert any("internal" in i for i in issues)
    assert any("external" in i for i in issues)


# ── check_grounded_numbers ─────────────────────────────────────────────────────

_RATE_LINES = ["- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy"]


def test_grounded_numbers_matching_the_facts_pass():
    content = "Electronics attract 0% import duty and 16% VAT on arrival."
    assert quality.check_grounded_numbers(content, _RATE_LINES, _SITE.vocab.charge_names) == []


def test_grounded_numbers_flags_an_invented_duty_figure():
    content = "Electronics attract 18% import duty in Kenya."
    issues = quality.check_grounded_numbers(content, _RATE_LINES, _SITE.vocab.charge_names)
    assert len(issues) == 1 and "18%" in issues[0]


def test_grounded_numbers_ignores_unrelated_percentages():
    """A percentage with no charge word nearby is never flagged — avoids false positives."""
    content = "This guide covers 100% of what importers need to know."
    assert quality.check_grounded_numbers(content, _RATE_LINES, _SITE.vocab.charge_names) == []


def test_grounded_numbers_skipped_when_no_rate_lines_supplied():
    """Nothing to check against on a provider-only / cross-country post."""
    content = "Some marketplaces charge an estimated 25% duty at checkout."
    assert quality.check_grounded_numbers(content, [], _SITE.vocab.charge_names) == []


def test_grounded_numbers_checks_sentence_by_sentence():
    """A duty word in one sentence doesn't make an unrelated sentence's % suspect."""
    content = "Import duty rules vary by product. Shipping delays affect about 30% of orders."
    assert quality.check_grounded_numbers(content, _RATE_LINES, _SITE.vocab.charge_names) == []


# ── evaluate (end to end) ─────────────────────────────────────────────────────


def test_evaluate_clean_draft_has_no_issues():
    draft = _draft(_body(1200))
    issues = quality.evaluate(
        draft, refs=_REFS, site=_SITE, link_ctx=_GOOD_LINKS,
        word_count_target=1200, rate_lines=_RATE_LINES,
    )
    assert issues == ()


def test_evaluate_collects_every_kind_of_issue():
    bad_content = "Here is the guide with 99% import duty. " + "unlock " * 5
    draft = _draft(bad_content)
    issues = quality.evaluate(
        draft, refs=_REFS, site=_SITE, link_ctx=LinkContext(),
        word_count_target=1200, rate_lines=_RATE_LINES,
    )
    joined = " | ".join(issues)
    assert "opening" in joined          # title not in lead
    assert "unlock" in joined           # banned word
    assert "floor" in joined            # too short
    assert "internal link" in joined    # no links at all
    assert "external link" in joined
    assert "99%" in joined              # invented duty figure


# ── fix_nudge ──────────────────────────────────────────────────────────────────


def test_fix_nudge_lists_every_issue_and_asks_for_the_full_json_again():
    nudge = quality.fix_nudge(("Issue one.", "Issue two."))
    assert "- Issue one." in nudge and "- Issue two." in nudge
    assert "```json" in nudge
    assert "every key again" in nudge
