"""Offline tests for JSON-draft extraction and validation.

These cover the fragile part of the pipeline — coaxing a clean draft object out
of the messy text an 8B model emits — without touching the network or DB.
"""

import pytest

from app.generation.prompts import REQUIRED_KEYS
from app.generation.writer import _to_draft, extract_json

_VALID = {
    "title": "Import Duty on Electronics in Kenya",
    "meta_description": "How duty, VAT and RDL apply to electronics imports into Kenya.",
    "content": "## Intro\n\nBody text here.",
    "category": "Electronics",
    "image_query": "kenya electronics",
}


def test_extract_fenced_json():
    """A clean ```json fenced block parses to the expected dict."""
    text = 'Here you go:\n```json\n{"a": 1, "b": "two"}\n```\nThanks!'
    assert extract_json(text) == {"a": 1, "b": "two"}


def test_extract_bare_object_without_fence():
    """Falls back to the widest brace span when there's no code fence."""
    text = 'Sure. {"title": "x", "n": 2} hope that helps'
    assert extract_json(text) == {"title": "x", "n": 2}


def test_extract_prefers_fenced_over_surrounding_prose():
    """Prose containing stray braces shouldn't break fenced extraction."""
    text = 'Note {not json} then:\n```json\n{"ok": true}\n```'
    assert extract_json(text) == {"ok": True}


def test_extract_raises_on_no_json():
    """Plain prose with no JSON object raises ValueError (triggers a retry)."""
    with pytest.raises(ValueError):
        extract_json("I could not complete that request.")


def test_to_draft_accepts_complete_object():
    """A fully-populated object validates and coerces to a Draft."""
    draft = _to_draft(dict(_VALID))
    assert draft.title == _VALID["title"]
    assert draft.category == "Electronics"


@pytest.mark.parametrize("missing", REQUIRED_KEYS)
def test_to_draft_rejects_missing_field(missing):
    """Any missing required field raises ValueError so the caller retries/skips."""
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
