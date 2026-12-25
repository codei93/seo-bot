"""Integration tests for the quality auto-fix loop inside `writer.generate_draft`.

`tests/test_quality.py` pins each check in isolation; these pin the *loop*:
a clean draft costs exactly one model call, a fixable issue costs one more and
comes back clean, and a draft that never clears its issues still returns
(rather than raising) after `quality.MAX_FIX_ATTEMPTS` extra turns, with
`remaining_issues` reporting what's still wrong.
"""

import json

import pytest

from app.generation import keywords as kw
from app.generation import quality, writer
from app.generation.references import Refs
from app.models import ArticleContext, Country, Link, LinkContext, ResearchResult
from helpers import FIXTURES, fixture_ref_locations, make_site

_KE = Country(id="ke", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)
_SITE = make_site()
_REFS = Refs(fixture_ref_locations())
_FAQS = [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)]
_KEYWORD = "Import Duty on Electronics in Kenya"
_TITLE = "How Much Import Duty on Electronics in Kenya in 2026?"
_FORCED_TITLE = "Import Duty on Electronics in Kenya: Full 2026 Guide"
_META = (
    "Import Duty on Electronics in Kenya: see how duty, VAT, excise and levy "
    "stack up, with a worked landed-cost example and practical clearance tips."
)
_TLDR = "Import Duty on Electronics in Kenya depends on duty, VAT and other charges."
_LINKS = LinkContext(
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
_LINK_MD = " ".join(f"[{l.suggested_anchor}]({l.url})" for l in (*_LINKS.internal, *_LINKS.external))


def _ctx():
    return ArticleContext(
        country=_KE,
        rate_lines=["- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy"],
        category_names=["Electronics"],
    )


def _research():
    return ResearchResult(format="guide", word_count_target=1000, h2_topics=("A", "B", "C"), paa_questions=("Q?",))


def _body(words: int) -> str:
    """A body that opens with the title, has every required link, and no banned words."""
    lead = f"{_TITLE} is explained in full below, with {_LINK_MD} for reference. "
    filler = " ".join(["word"] * max(words - len(lead.split()), 0))
    return lead + filler


def _output(
    content: str,
    *,
    title: str = _TITLE,
    meta_description: str = _META,
    tldr: str = _TLDR,
) -> str:
    obj = {
        "title": title, "meta_description": meta_description, "content": content,
        "category": "Electronics", "image_query": "kenya electronics", "tldr": tldr,
        "keyword_cluster": ["a", "b", "c", "d"], "faqs": _FAQS,
    }
    return f"```json\n{json.dumps(obj)}\n```"


def test_a_clean_draft_costs_exactly_one_model_call(monkeypatch):
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return _output(_body(1000))  # within [800, 1500] for a 1000-word target

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert issues == ()
    assert len(calls) == 1  # no fix round triggered


def test_a_fixable_issue_is_fixed_in_one_extra_round(monkeypatch):
    """First reply is too short; the fix-round reply is a clean length."""
    replies = [_output(_body(100)), _output(_body(1000))]
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(messages[-1]["content"] if len(messages) > 1 else None)
        return replies[len(calls) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert issues == ()
    assert len(calls) == 2
    # The second call's user turn is the fix nudge, naming the actual problem.
    assert "floor" in calls[1]
    assert draft.content == _body(1000)


def test_an_unfixable_issue_still_returns_after_the_budget(monkeypatch):
    """Same (too-short) reply every time: never raises, costs 1 + MAX_FIX_ATTEMPTS calls."""
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return _output(_body(100))  # always too short, never improves

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(calls) == 1 + quality.MAX_FIX_ATTEMPTS
    assert issues != ()
    assert any("floor" in i for i in issues)
    assert draft.content == _body(100)  # the last (best available) draft is kept


def test_a_fix_round_that_fails_to_parse_keeps_the_last_good_draft(monkeypatch):
    """A malformed fix-round reply doesn't crash the run or lose the earlier draft."""
    replies = [_output(_body(100)), "not valid json at all"]
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return replies[len(calls) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(calls) == 2  # stopped after the unparseable fix round, didn't retry further
    assert draft.content == _body(100)
    assert any("floor" in i for i in issues)


def test_grounded_number_issue_is_fixable_too(monkeypatch):
    """A quality issue outside 'length' (an invented duty figure) also drives a fix round."""
    bad = _output(_body(1000).replace("word", "18% import duty", 1))
    good = _output(_body(1000))
    replies = [bad, good]
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return replies[len(calls) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(calls) == 2
    assert issues == ()


# ── Editorial title contract ──────────────────────────────────────────────────


def test_off_contract_title_retries_with_a_targeted_nudge(monkeypatch):
    """A title equal to the keyword is rejected before quality and retried."""
    replies = [_output(_body(1000), title=_KEYWORD), _output(_body(1000))]
    nudges = []

    def _chat(cfg, messages, **kw):
        nudges.append(messages[-1]["content"] if len(messages) > 1 else None)
        return replies[len(nudges) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(nudges) == 2
    assert "editorial headline" in nudges[1]
    assert _KEYWORD in nudges[1]
    assert draft.title == _TITLE
    assert issues == ()


def test_persistently_off_contract_title_fails_after_retries(monkeypatch):
    """After retries, an invalid title fails the keyword instead of publishing."""
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return _output(_body(1000), title="Kenya Electronics Buying Guide")

    monkeypatch.setattr(writer.llm, "chat", _chat)
    with pytest.raises(ValueError, match="must contain the target keyword"):
        writer.generate_draft(
            None, _ctx(), ["Electronics"],
            site=_SITE, category="Electronics", keyword=_KEYWORD,
            research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
        )
    assert len(calls) == 3


def test_broken_meta_tldr_and_first_heading_retry_with_all_fixes_at_once(monkeypatch):
    """Every placement violation is reported together in one targeted nudge."""
    bad = _output(
        "## Introduction\n\n" + _body(1000),
        meta_description="Too short and missing the keyword.",
        tldr="Customs charges apply on arrival.",
    )
    good = _output("## Import Duty on Electronics in Kenya\n\n" + _body(1000))
    replies = [bad, good]
    nudges = []

    def _chat(cfg, messages, **kw):
        nudges.append(messages[-1]["content"] if len(messages) > 1 else None)
        return replies[len(nudges) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(nudges) == 2
    assert "meta_description" in nudges[1]
    assert "Quick answer" in nudges[1]
    assert "first heading" in nudges[1]
    assert draft.title == _TITLE
    assert issues == ()


def test_meta_description_length_and_frontload_quality_issues_auto_fix(monkeypatch):
    """Meta length/front-loading is advisory quality and gets a fix round."""
    bad = _output(
        "## Import Duty on Electronics in Kenya\n\n" + _body(1000),
        meta_description=f"{_KEYWORD} is too short and misses the mobile hook.",
    )
    good = _output("## Import Duty on Electronics in Kenya\n\n" + _body(1000))
    replies = [bad, good]
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(messages[-1]["content"] if len(messages) > 1 else None)
        return replies[len(calls) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(calls) == 2
    assert "120-155" in calls[1]
    assert issues == ()
    assert draft.meta_description == _META


# ── Optional supplied editorial title ────────────────────────────────────────


def test_forced_title_overrides_model_title_without_extra_retry(monkeypatch):
    """The supplied title wins even when the model's own title would fail."""
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(messages[0]["content"])
        return _output(_body(1000), title=_KEYWORD)

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
        forced_title=_FORCED_TITLE,
    )
    assert len(calls) == 1
    assert _FORCED_TITLE in calls[0]
    assert draft.title == _FORCED_TITLE
    assert issues == ()


@pytest.mark.parametrize("bad_title", ["Electronics Buying Guide", _KEYWORD])
def test_invalid_forced_title_fails_before_any_model_call(monkeypatch, bad_title):
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return _output(_body(1000))

    monkeypatch.setattr(writer.llm, "chat", _chat)
    with pytest.raises(ValueError, match="Invalid forced title"):
        writer.generate_draft(
            None, _ctx(), ["Electronics"],
            site=_SITE, category="Electronics", keyword=_KEYWORD,
            research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
            forced_title=bad_title,
        )
    assert calls == []


def test_forced_title_survives_quality_fix_round(monkeypatch):
    replies = [
        _output(_body(100), title=_KEYWORD),
        _output(_body(1000), title=_KEYWORD),
    ]
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(messages[-1]["content"] if len(messages) > 1 else None)
        return replies[len(calls) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
        forced_title=_FORCED_TITLE,
    )
    assert len(calls) == 2
    assert "floor" in calls[1]
    assert draft.title == _FORCED_TITLE
    assert draft.content == _body(1000)
    assert issues == ()


def test_forced_title_survives_keyword_placement_retry(monkeypatch):
    replies = [
        _output("## Introduction\n\n" + _body(1000), title=_KEYWORD),
        _output("## Import Duty on Electronics in Kenya\n\n" + _body(1000), title=_KEYWORD),
    ]
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(messages[-1]["content"] if len(messages) > 1 else None)
        return replies[len(calls) - 1]

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
        forced_title=_FORCED_TITLE,
    )
    assert len(calls) == 2
    assert "first heading" in calls[1]
    assert draft.title == _FORCED_TITLE
    assert issues == ()


def test_forced_title_survives_keyword_backfill(monkeypatch):
    required = ("do you pay import tax",)
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(1)
        return _output(_body(1000), title=_KEYWORD)

    monkeypatch.setattr(writer.llm, "chat", _chat)
    draft, _issues = writer.generate_draft(
        None, _ctx(), ["Electronics"],
        site=_SITE, category="Electronics", keyword=_KEYWORD,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
        required_keywords=required, forced_title=_FORCED_TITLE,
    )
    assert len(calls) == 3
    assert draft.title == _FORCED_TITLE
    assert kw.missing_keywords(draft.content, draft.tldr, draft.faqs, required) == []
