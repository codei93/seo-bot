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
_VALID = {
    "title": "Import Duty on Electronics in Kenya",
    "meta_description": "How duty, VAT and RDL apply to electronics imports into Kenya.",
    "content": "## Intro\n\nThis article covers do you pay import tax naturally.",
    "category": "Electronics",
    "image_query": "kenya electronics",
    "tldr": "Electronics imports into Kenya attract duty plus VAT.",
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
        site=_SITE, category="Electronics", keyword="Import Duty on Electronics in Kenya",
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
        site=_SITE, category="Electronics", keyword="Import Duty on Electronics in Kenya",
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
