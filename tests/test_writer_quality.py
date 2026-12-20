"""Integration tests for the quality auto-fix loop inside `writer.generate_draft`.

`tests/test_quality.py` pins each check in isolation; these pin the *loop*:
a clean draft costs exactly one model call, a fixable issue costs one more and
comes back clean, and a draft that never clears its issues still returns
(rather than raising) after `quality.MAX_FIX_ATTEMPTS` extra turns, with
`remaining_issues` reporting what's still wrong.
"""

import json

from app.generation import quality, writer
from app.generation.references import Refs
from app.models import ArticleContext, Country, Link, LinkContext, ResearchResult
from helpers import FIXTURES, fixture_ref_locations, make_site

_KE = Country(id="ke", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)
_SITE = make_site()
_REFS = Refs(fixture_ref_locations())
_FAQS = [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)]
_TITLE = "Import Duty on Electronics in Kenya"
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


def _output(content: str) -> str:
    obj = {
        "title": _TITLE, "meta_description": "m", "content": content, "category": "Electronics",
        "image_query": "kenya electronics", "tldr": "A short answer.",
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
        site=_SITE, category="Electronics", keyword=_TITLE,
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
        site=_SITE, category="Electronics", keyword=_TITLE,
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
        site=_SITE, category="Electronics", keyword=_TITLE,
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
        site=_SITE, category="Electronics", keyword=_TITLE,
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
        site=_SITE, category="Electronics", keyword=_TITLE,
        research=_research(), cluster=["a", "b"], links=_LINKS, refs=_REFS,
    )
    assert len(calls) == 2
    assert issues == ()
