"""Offline tests for JSON-draft extraction and validation.

These cover the fragile part of the pipeline — coaxing a clean, contract-valid
draft object out of the messy text an 8B model emits — without touching the
network or DB. The contract now includes `tldr`, `keyword_cluster`, and `faqs`.
"""

import pytest

from app.generation.writer import FaqsShortfall, _to_draft, extract_json

# A valid full object: 5 hard fields + tldr + 6 faqs + cluster.
_FAQS = [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)]
_VALID = {
    "title": "Import Duty on Electronics in Kenya",
    "meta_description": "How duty, VAT and RDL apply to electronics imports into Kenya.",
    "content": "## Intro\n\nBody text here with a couple of sentences. And another one.",
    "category": "Electronics",
    "image_query": "kenya electronics",
    "tldr": "Electronics imports into Kenya attract duty plus VAT on the duty-inclusive value.",
    "keyword_cluster": ["a", "b", "c", "d"],
    "faqs": _FAQS,
}

_HARD_KEYS = ("title", "meta_description", "content", "category", "image_query")


def test_extract_fenced_json():
    """A clean ```json fenced block parses to the expected dict."""
    text = 'Here you go:\n```json\n{"a": 1, "b": "two"}\n```\nThanks!'
    assert extract_json(text) == {"a": 1, "b": "two"}


def test_extract_bare_object_without_fence():
    """Falls back to the widest brace span when there's no code fence."""
    text = 'Sure. {"title": "x", "n": 2} hope that helps'
    assert extract_json(text) == {"title": "x", "n": 2}


def test_extract_raises_on_no_json():
    """Plain prose with no JSON object raises ValueError (triggers a retry)."""
    with pytest.raises(ValueError):
        extract_json("I could not complete that request.")


def test_to_draft_accepts_complete_object():
    """A fully-populated object validates and coerces to a Draft."""
    draft = _to_draft(dict(_VALID))
    assert draft.title == _VALID["title"]
    assert draft.category == "Electronics"
    assert len(draft.faqs) == 6
    assert draft.keyword_cluster == ("a", "b", "c", "d")
    assert draft.tldr.startswith("Electronics imports")


@pytest.mark.parametrize("missing", _HARD_KEYS)
def test_to_draft_rejects_missing_hard_field(missing):
    """Any missing hard field raises ValueError so the caller retries/skips."""
    obj = dict(_VALID)
    del obj[missing]
    with pytest.raises(ValueError):
        _to_draft(obj)


def test_to_draft_rejects_blank_field():
    """Whitespace-only values count as missing — guards against empty content."""
    obj = dict(_VALID)
    obj["content"] = "   "
    with pytest.raises(ValueError):
        _to_draft(obj)


def test_to_draft_missing_faqs_raises_shortfall():
    """No faqs at all is a shortfall (caller nudges, then soft-degrades)."""
    obj = dict(_VALID)
    del obj["faqs"]
    with pytest.raises(FaqsShortfall):
        _to_draft(obj)


def test_to_draft_too_few_faqs_raises_shortfall_on_first_pass():
    """Below the first-pass minimum (6) raises so the writer can nudge."""
    obj = dict(_VALID)
    obj["faqs"] = _FAQS[:2]
    with pytest.raises(FaqsShortfall):
        _to_draft(obj, min_faqs=6)


def test_to_draft_soft_degrades_to_min_faqs():
    """With min_faqs=3, three valid FAQs are accepted (soft-degrade path)."""
    obj = dict(_VALID)
    obj["faqs"] = _FAQS[:3]
    draft = _to_draft(obj, min_faqs=3)
    assert len(draft.faqs) == 3


def test_to_draft_drops_malformed_faq_items():
    """A faq item missing an answer is dropped; remaining valid ones counted."""
    obj = dict(_VALID)
    obj["faqs"] = _FAQS[:3] + [{"question": "Only a question?"}]
    draft = _to_draft(obj, min_faqs=3)
    assert len(draft.faqs) == 3  # the malformed one is gone


def test_to_draft_cluster_falls_back_when_missing():
    """A missing/short cluster falls back to the passed-in fallback cluster."""
    obj = dict(_VALID)
    del obj["keyword_cluster"]
    draft = _to_draft(obj, fallback_cluster=("p", "q", "r", "s"))
    assert draft.keyword_cluster == ("p", "q", "r", "s")


def test_to_draft_derives_tldr_when_missing():
    """A missing tldr is derived from the first sentences of the body."""
    obj = dict(_VALID)
    del obj["tldr"]
    draft = _to_draft(obj)
    assert "Body text here" in draft.tldr


def test_to_draft_strips_disallowed_links():
    """Links whose URL isn't allowed are stripped to their anchor text."""
    obj = dict(_VALID)
    obj["content"] = (
        "See [the calculator](https://dutypricing.com/en) and "
        "[a scam](https://evil.example) here."
    )
    draft = _to_draft(obj, allowed_urls={"https://dutypricing.com/en"})
    assert "https://dutypricing.com/en" in draft.content
    assert "evil.example" not in draft.content
    assert "a scam" in draft.content  # anchor text kept
