"""Offline tests for secondary-keyword coverage.

Covers the pure helpers (`normalize`, `missing_keywords`, `backfill_faqs`) and
the end-to-end guarantee in `writer.generate_draft`: a model that keeps omitting
a required phrase still yields a Draft containing every phrase, via the final
FAQ backfill. No network — `llm.chat` is monkeypatched.
"""

import json

import pytest

from app.generation import keywords as kw
from app.generation import writer
from app.generation.references import Refs
from app.models import ArticleContext, Country, LinkContext, ResearchResult
from helpers import FIXTURES, fixture_ref_locations, make_site

_KE = Country(id="ke", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)
_SITE = make_site()
_REFS = Refs(fixture_ref_locations())


# ── Pure helpers ─────────────────────────────────────────────────────────────


def test_normalize_casefolds_and_collapses_whitespace():
    assert kw.normalize("  Do  You\nPay Tax ") == "do you pay tax"


def test_title_keyword_problem_accepts_editorial_headline_with_keyword():
    assert kw.title_keyword_problem(
        "How to Calculate Kenya Electronics Duties 2026",
        "kenya electronics duties",
    ) is None


def test_title_keyword_problem_ignores_case_and_whitespace():
    assert kw.title_keyword_problem(
        "HOW TO CALCULATE   Kenya\nElectronics Duties",
        "kenya electronics duties",
    ) is None


def test_title_keyword_problem_requires_contiguous_keyword_phrase():
    assert kw.title_keyword_problem(
        "How to Calculate Kenya Import Electronics Duties",
        "kenya electronics duties",
    ) is not None


def test_title_keyword_problem_rejects_title_equal_to_keyword():
    issue = kw.title_keyword_problem(
        "Kenya Electronics Duties",
        "kenya electronics duties",
    )
    assert issue is not None and "distinct editorial headline" in issue


def test_title_keyword_problem_rejects_title_missing_keyword():
    issue = kw.title_keyword_problem(
        "How Much Tax on Electronics in Kenya?",
        "kenya electronics duties",
    )
    assert issue is not None and "must contain the target keyword" in issue


def test_title_keyword_problem_empty_keyword_is_noop():
    assert kw.title_keyword_problem("Any title", "  ") is None


def test_meta_description_keyword_problem_requires_keyword():
    assert kw.meta_description_keyword_problem(
        "Kenya electronics duties: calculate duty, VAT and levy before you import.",
        "kenya electronics duties",
    ) is None
    issue = kw.meta_description_keyword_problem("A guide to importing goods.", "kenya electronics duties")
    assert issue is not None and "must contain the target keyword" in issue


def test_quick_answer_keyword_problem_requires_keyword():
    assert kw.quick_answer_keyword_problem(
        "Kenya electronics duties depend on duty, VAT and levy.", "kenya electronics duties"
    ) is None
    issue = kw.quick_answer_keyword_problem("Customs charges apply on arrival.", "kenya electronics duties")
    assert issue is not None and "Quick answer" in issue


def test_first_markdown_heading_ignores_code_fences():
    content = "```\n## Not a heading\n```\n\n## Real Heading\n\nBody."
    assert kw.first_markdown_heading(content) == "Real Heading"


def test_first_heading_keyword_problem_checks_first_content_heading():
    assert kw.first_heading_keyword_problem(
        "## Kenya Electronics Duties\n\nBody.", "kenya electronics duties"
    ) is None
    issue = kw.first_heading_keyword_problem(
        "## Introduction\n\nBody mentions kenya electronics duties later.", "kenya electronics duties"
    )
    assert issue is not None and "first heading" in issue


def test_first_heading_keyword_problem_allows_title_when_no_heading():
    assert kw.first_heading_keyword_problem("Plain body text.", "kenya electronics duties") is None


def test_keyword_placement_problems_collects_all_four_surfaces():
    problems = kw.keyword_placement_problems(
        title="Kenya Electronics Duties",
        meta_description="Kenya electronics duties explained for importers.",
        tldr="Kenya electronics duties apply on arrival.",
        content="## Introduction\n\nBody.",
        keyword="kenya electronics duties",
    )
    assert len(problems) == 2  # title equals keyword + first heading missing it


def test_missing_keywords_finds_absent_phrase():
    missing = kw.missing_keywords(
        "Body about import duty.", "", (), ["import duty", "customs value"]
    )
    assert missing == ["customs value"]


def test_missing_keywords_ignores_case_and_whitespace():
    """A phrase present with different case/wrapping counts as present."""
    content = "Do you have to pay\ncustoms on AliExpress orders?"
    missing = kw.missing_keywords(
        content, "", (), ["Do You Have To Pay Customs On AliExpress"]
    )
    assert missing == []


def test_missing_keywords_detects_phrase_only_in_faq_answer():
    """Text hidden in a FAQ answer counts — it's part of the visible article."""
    faqs = ({"question": "Q?", "answer": "Yes, does aliexpress pay customs indeed."},)
    missing = kw.missing_keywords("Body.", "", faqs, ["does aliexpress pay customs"])
    assert missing == []


def test_missing_keywords_empty_required_is_noop():
    assert kw.missing_keywords("anything", "", (), []) == []


def test_missing_keywords_preserves_order_and_dedupes():
    missing = kw.missing_keywords(
        "", "", (), ["beta", "alpha", "BETA", "alpha"]
    )
    assert missing == ["beta", "alpha"]


def test_backfill_faqs_appends_one_per_missing_with_exact_phrase():
    base = ({"question": "Existing?", "answer": "Yes."},)
    out = kw.backfill_faqs(base, ["does aliexpress pay customs"], "Kenya")
    assert len(out) == 2
    added = out[-1]
    assert "does aliexpress pay customs".casefold() in added["question"].casefold()
    assert "Kenya" in added["answer"]


def test_backfill_faqs_capitalizes_and_adds_question_mark():
    out = kw.backfill_faqs((), ["do i pay tax on aliexpress"], "Kenya")
    q = out[0]["question"]
    assert q[0].isupper()
    assert q.endswith("?")


def test_backfill_faqs_empty_missing_adds_nothing():
    base = ({"question": "Q?", "answer": "A."},)
    assert kw.backfill_faqs(base, [], "Kenya") == base


def test_count_present_counts_present_and_total():
    faqs = ({"question": "Does aliexpress pay customs?", "answer": "No."},)
    present, total = kw.count_present(
        "Body about import duty here.",
        "",
        faqs,
        ["import duty", "does aliexpress pay customs", "totally absent"],
    )
    assert (present, total) == (2, 3)


def test_count_present_dedupes_and_ignores_blanks():
    present, total = kw.count_present(
        "Import duty applies.", "", (), ["import duty", "Import Duty", "  "]
    )
    assert (present, total) == (1, 1)


def test_count_present_empty_phrases_is_zero():
    assert kw.count_present("anything", "", (), []) == (0, 0)


# ── _to_draft keyword gate ───────────────────────────────────────────────────

_FAQS = [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)]
_KEYWORD = "Import Duty on Electronics in Kenya"
_VALID = {
    "title": "How Much Import Duty on Electronics in Kenya in 2026?",
    "meta_description": (
        "Import Duty on Electronics in Kenya: see how duty, VAT, excise and levy "
        "stack up, with a worked landed-cost example and practical clearance tips."
    ),
    "content": (
        "## Import Duty on Electronics in Kenya\n\n"
        "Import Duty on Electronics in Kenya is covered here, including whether "
        "do you pay import tax naturally."
    ),
    "category": "Electronics",
    "image_query": "kenya electronics",
    "tldr": "Import Duty on Electronics in Kenya depends on duty, VAT and other charges.",
    "keyword_cluster": ["a", "b", "c", "d"],
    "faqs": _FAQS,
}


def test_to_draft_raises_keyword_shortfall_when_absent():
    with pytest.raises(writer.KeywordShortfall) as exc:
        writer._to_draft(dict(_VALID), required_keywords=("do you pay import tax", "totally absent phrase"))
    assert exc.value.missing == ["totally absent phrase"]


def test_to_draft_passes_when_all_keywords_present():
    draft = writer._to_draft(dict(_VALID), required_keywords=("do you pay import tax",))
    assert draft.title == _VALID["title"]


def test_to_draft_passes_with_distinct_editorial_title_containing_keyword():
    draft = writer._to_draft(dict(_VALID), keyword=_KEYWORD)
    assert draft.title == _VALID["title"]


def test_to_draft_raises_title_shortfall_when_keyword_missing_from_title():
    with pytest.raises(writer.KeywordPlacementShortfall, match="must contain the target keyword"):
        writer._to_draft(dict(_VALID), keyword="customs clearance Kenya")


def test_to_draft_raises_title_shortfall_when_title_equals_keyword():
    obj = dict(_VALID, title=_KEYWORD)
    with pytest.raises(writer.KeywordPlacementShortfall, match="distinct editorial headline"):
        writer._to_draft(obj, keyword=_KEYWORD)


def test_to_draft_raises_placement_shortfall_for_meta_quick_answer_and_heading():
    obj = dict(
        _VALID,
        meta_description="A guide to importing goods into Kenya.",
        tldr="Customs charges apply on arrival.",
        content="## Introduction\n\nBody.",
    )
    with pytest.raises(writer.KeywordPlacementShortfall) as exc:
        writer._to_draft(obj, keyword=_KEYWORD)
    joined = " ".join(exc.value.problems)
    assert "meta_description" in joined
    assert "Quick answer" in joined
    assert "first heading" in joined


# ── generate_draft end-to-end guarantee (mocked model) ───────────────────────


def _ctx():
    return ArticleContext(
        country=_KE,
        rate_lines=["- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy"],
        category_names=["Electronics"],
    )


def _research():
    return ResearchResult(
        format="guide",
        word_count_target=1200,
        h2_topics=("A", "B", "C"),
        paa_questions=("Q1?", "Q2?"),
    )


def _model_output(faqs=_FAQS, extra_content=""):
    obj = dict(_VALID)
    obj["faqs"] = faqs
    obj["content"] = _VALID["content"] + extra_content
    return f"```json\n{json.dumps(obj)}\n```"


def test_generate_draft_backfills_persistently_missing_keyword(monkeypatch):
    """A model that never places a required phrase still yields full coverage."""
    required = ("do you pay import tax", "does aliexpress pay customs")

    # The model always returns the same draft, which is missing the 2nd phrase.
    monkeypatch.setattr(writer.llm, "chat", lambda cfg, messages, **kw: _model_output())

    draft, _issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=list(required),
        links=LinkContext(), refs=_REFS,
        required_keywords=required,
    )

    # Every required phrase now appears somewhere (body/tldr/FAQ).
    assert kw.missing_keywords(draft.content, draft.tldr, draft.faqs, required) == []
    # The gap was closed by an appended FAQ, not by mangling the body.
    assert any("does aliexpress pay customs" in f["question"].casefold() for f in draft.faqs)


def test_generate_draft_no_backfill_when_model_complies(monkeypatch):
    """If the model includes every phrase, no FAQ is appended."""
    required = ("do you pay import tax",)
    monkeypatch.setattr(writer.llm, "chat", lambda cfg, messages, **kw: _model_output())

    draft, _issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=list(required),
        links=LinkContext(), refs=_REFS,
        required_keywords=required,
    )
    assert len(draft.faqs) == 6  # unchanged


def test_backfill_faqs_names_the_sites_tool():
    """The closing sentence uses the site's own call-to-action, not a hardcoded brand."""
    out = kw.backfill_faqs((), ["x"], "Kenya", cta="the Acme estimator")
    assert "Use the Acme estimator to get the exact figure" in out[0]["answer"]
    assert "DutyPricing" not in out[0]["answer"]
