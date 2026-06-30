"""Offline tests for SERP-research parsing and the keyword cluster.

No network: we test the pure coercion/fallback logic and the deterministic
cluster builder directly.
"""

from app.generation.research import _coerce, _extract_json, _fallback, build_cluster
from app.models import Country

_KE = Country(id="c", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)


def test_build_cluster_shape():
    """Cluster is 4–6 phrases, primary first, includes country+category tokens."""
    cluster = build_cluster("Kenya electronics import duty", _KE, "Electronics")
    assert 4 <= len(cluster) <= 6
    assert cluster[0] == "Kenya electronics import duty"
    joined = " ".join(cluster).lower()
    assert "kenya" in joined
    assert "electronics" in joined


def test_build_cluster_dedupes():
    """No duplicate phrases even if templates collide with the primary."""
    cluster = build_cluster("electronics import duty kenya", _KE, "Electronics")
    assert len(cluster) == len({c.casefold() for c in cluster})


def test_coerce_clean_object():
    """A well-formed research object passes through with values intact."""
    obj = {
        "format": "guide",
        "word_count_target": 1300,
        "h2_topics": ["A", "B", "C", "D"],
        "paa_questions": ["Q1?", "Q2?"],
    }
    res = _coerce(obj, "kw", "Kenya", "Electronics")
    assert res.format == "guide"
    assert res.word_count_target == 1300
    assert res.h2_topics == ("A", "B", "C", "D")
    assert res.paa_questions == ("Q1?", "Q2?")


def test_coerce_bad_format_defaults_to_guide():
    obj = {"format": "essay", "word_count_target": 1200, "h2_topics": ["A", "B", "C"]}
    assert _coerce(obj, "kw", "Kenya", "Electronics").format == "guide"


def test_coerce_clamps_word_count():
    low = _coerce({"word_count_target": 100, "h2_topics": ["A", "B", "C"]}, "k", "Kenya", "E")
    high = _coerce({"word_count_target": 9000, "h2_topics": ["A", "B", "C"]}, "k", "Kenya", "E")
    assert low.word_count_target == 900
    assert high.word_count_target == 1800


def test_coerce_thin_h2_uses_fallback_topics():
    """Fewer than 3 H2s falls back to the templated H2 list."""
    res = _coerce({"h2_topics": ["only one"]}, "kw", "Kenya", "Electronics")
    assert len(res.h2_topics) >= 3


def test_coerce_truncates_to_eight():
    obj = {"h2_topics": [f"H{i}" for i in range(20)], "paa_questions": [f"Q{i}" for i in range(20)]}
    res = _coerce(obj, "kw", "Kenya", "Electronics")
    assert len(res.h2_topics) == 8
    assert len(res.paa_questions) == 8


def test_fallback_is_well_formed():
    """The deterministic fallback always yields a usable guide structure."""
    fb = _fallback("kw", "Kenya", "Electronics")
    assert fb.format == "guide"
    assert fb.word_count_target == 1200
    assert len(fb.h2_topics) >= 3
    assert fb.paa_questions == ()


def test_extract_json_handles_fenced_and_bare():
    assert _extract_json('```json\n{"a": 1}\n```')["a"] == 1
    assert _extract_json('noise {"b": 2} tail')["b"] == 2
    assert _extract_json("no json here") is None
