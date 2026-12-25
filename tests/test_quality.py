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


_KEYWORD = "Import Duty on Electronics in Kenya"
_META = (
    "Import Duty on Electronics in Kenya: see how duty, VAT, excise and levy "
    "stack up, with a worked landed-cost example and practical clearance tips."
)


def _body(words: int, *, links: LinkContext = _GOOD_LINKS) -> str:
    lead = f"{_KEYWORD} is explained below. "
    link_md = " ".join(f"[{l.suggested_anchor}]({l.url})" for l in (*links.internal, *links.external))
    filler = " ".join(["word"] * max(words - len((lead + link_md).split()), 0))
    return lead + link_md + " " + filler


def _draft(
    content: str,
    title: str = "How Much Import Duty on Electronics in Kenya in 2026?",
    *,
    tldr: str = f"{_KEYWORD} is covered in this quick answer.",
    meta_description: str = _META,
) -> Draft:
    return Draft(
        title=title, meta_description=meta_description, content=content,
        category="Electronics", image_query="q", tldr=tldr,
        faqs=({"question": "Q?", "answer": "A."},),
    )


# ── check_keyword_in_quick_answer ────────────────────────────────────────────


def test_keyword_in_quick_answer_passes_when_present():
    assert quality.check_keyword_in_quick_answer(f"{_KEYWORD} is covered here.", _KEYWORD) is None


def test_keyword_in_quick_answer_fails_when_absent():
    issue = quality.check_keyword_in_quick_answer("Customs charges apply on arrival.", _KEYWORD)
    assert issue is not None and "Quick answer" in issue


def test_keyword_in_quick_answer_is_case_and_whitespace_insensitive():
    tldr = "IMPORT   duty on electronics in kenya is covered here."
    assert quality.check_keyword_in_quick_answer(tldr, _KEYWORD) is None


def test_keyword_in_quick_answer_does_not_count_body_text():
    """The published first paragraph is the Quick answer, not the later body."""
    assert quality.check_keyword_in_quick_answer("Customs charges apply on arrival.", _KEYWORD) is not None


# ── check_meta_description ────────────────────────────────────────────────────


def test_meta_description_passes_target_length_and_frontload():
    assert quality.check_meta_description(_META, _KEYWORD) == []


def test_meta_description_flags_out_of_range_length():
    issues = quality.check_meta_description(f"{_KEYWORD} is a short meta.", _KEYWORD)
    assert any("120-155" in issue for issue in issues)


def test_meta_description_flags_keyword_not_frontloaded():
    long_prefix = (
        "A detailed practical guide for importers covering many costs, rules, "
        "paperwork and clearance steps before arrival. "
    )
    meta = long_prefix + _KEYWORD + " " + "x" * 40
    issues = quality.check_meta_description(meta, _KEYWORD)
    assert any("front-load" in issue for issue in issues)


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
        draft, keyword=_KEYWORD,
        refs=_REFS, site=_SITE, link_ctx=_GOOD_LINKS,
        word_count_target=1200, rate_lines=_RATE_LINES,
    )
    assert issues == ()


def test_evaluate_collects_every_kind_of_issue():
    bad_content = "Here is the guide with 99% import duty. " + "unlock " * 5
    draft = _draft(
        bad_content, tldr="Customs applies on arrival.",
        meta_description=f"{_KEYWORD} is too short.",
    )
    issues = quality.evaluate(
        draft, keyword=_KEYWORD,
        refs=_REFS, site=_SITE, link_ctx=LinkContext(),
        word_count_target=1200, rate_lines=_RATE_LINES,
    )
    joined = " | ".join(issues)
    assert "Quick answer" in joined     # keyword missing from tldr
    assert "120-155" in joined          # meta description too short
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
