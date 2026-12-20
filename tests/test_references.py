"""Offline tests for the reference-file loader and its distilled accessors.

Points the loader at the fixture reference files (not a real site's database
row) so the tests don't depend on the real brand files.
"""

import pytest

from app.generation.references import Refs
from helpers import fixture_ref_locations


@pytest.fixture
def refs() -> Refs:
    return Refs(fixture_ref_locations())


def test_banned_words(refs):
    words = refs.banned_words()
    assert "unlock" in words
    assert "leverage" in words
    assert "seamless" in words


def test_ai_tells_condensed_and_capped(refs):
    tells = refs.ai_tells()
    assert "-ing" in tells or "triplet" in tells
    assert len(tells) <= 601  # cap (+ ellipsis room)


def test_voice_rules_nonempty_and_capped(refs):
    rules = refs.voice_rules()
    assert "Answer first" in rules
    assert len(rules) <= 601


def test_brand_facts(refs):
    facts = refs.brand_facts()
    assert "customs-duty calculator" in facts
    assert "Key facts:" in facts


def test_pick_story_topical(refs):
    """The de-minimis story is picked when the terms point at it."""
    story = refs.pick_story("de minimis", "parcels")
    assert story is not None
    assert "de-minimis" in story.lower()


def test_pick_opinion_topical(refs):
    op = refs.pick_opinion("freight", "shipping")
    assert op is not None
    assert "freight" in op.lower() or "carriage" in op.lower()


def test_pick_story_returns_none_when_empty():
    """A site with no reference rows at all yields None, not a crash."""
    empty = Refs({})
    assert empty.pick_story("anything") is None
    assert empty.banned_words() == []


def test_a_reference_pointing_at_a_missing_file_degrades_the_same_way(tmp_path):
    """A row exists but the file it points to is gone — same graceful empty result."""
    missing = Refs({"voice": str(tmp_path / "does-not-exist.md")})
    assert missing.banned_words() == []
    assert missing.voice_rules() == ""


def test_pick_sources_country_then_global(refs):
    links = refs.pick_sources("Kenya", "KE", limit=3)
    urls = [l.url for l in links]
    # Country-specific first, then global fallback.
    assert "https://www.kra.go.ke" in urls
    assert any("wcoomd.org" in u for u in urls)
    assert all(l.external for l in links)


def test_pick_sources_unknown_country_falls_back_to_global(refs):
    links = refs.pick_sources("Atlantis", "ZZ", limit=2)
    assert links  # global entries still returned
    assert all(l.external for l in links)
