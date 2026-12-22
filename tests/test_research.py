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


# ── Competitor gap + pages_read (step 4) ─────────────────────────────────────


def test_coerce_carries_gap_and_pages_read():
    obj = {
        "format": "guide", "word_count_target": 1300,
        "h2_topics": ["A", "B", "C"], "paa_questions": ["Q?"],
        "gap": "Every top page gives a vague duty range; none shows a worked example.",
        "pages_read": 4,
    }
    res = _coerce(obj, "kw", "Kenya", "Electronics")
    assert res.competitor_gap == "Every top page gives a vague duty range; none shows a worked example."
    assert res.pages_read == 4


def test_coerce_clamps_pages_read_to_0_5():
    assert _coerce({"pages_read": 99, "h2_topics": ["A", "B", "C"]}, "k", "Kenya", "E").pages_read == 5
    assert _coerce({"pages_read": -3, "h2_topics": ["A", "B", "C"]}, "k", "Kenya", "E").pages_read == 0
    assert _coerce({"pages_read": "not a number", "h2_topics": ["A", "B", "C"]}, "k", "Kenya", "E").pages_read == 0


def test_coerce_missing_gap_defaults_to_empty():
    res = _coerce({"h2_topics": ["A", "B", "C"]}, "k", "Kenya", "E")
    assert res.competitor_gap == "" and res.pages_read == 0


def test_coerce_truncates_an_overlong_gap():
    obj = {"h2_topics": ["A", "B", "C"], "gap": "x" * 1000}
    assert len(_coerce(obj, "k", "Kenya", "E").competitor_gap) == 400


def test_fallback_has_no_gap_and_zero_pages_read():
    """A total search failure must never claim a competitive edge it doesn't have."""
    fb = _fallback("kw", "Kenya", "Electronics")
    assert fb.competitor_gap == "" and fb.pages_read == 0


def test_research_prompt_asks_for_real_pages_not_just_search():
    from app.generation.research import _research_prompt
    prompt = _research_prompt("kenya electronics duty", "Kenya", "Electronics")
    assert "web_fetch" in prompt
    assert "positions 1-5" in prompt
    assert '"gap"' in prompt and '"pages_read"' in prompt


# ── Vocab threading (step 6 fix: no hardcoded VAT/de-minimis wording) ────────


def test_build_cluster_uses_the_sites_own_vocab_not_vat():
    from app.sites import Vocab

    vocab = Vocab(charge_names=("duty", "MPF", "HMF"), rate_noun="tariff rates",
                  threshold_label="Section 321 de-minimis")
    cluster = build_cluster("x", _KE, "Electronics", vocab=vocab)
    joined = " | ".join(cluster)
    assert "VAT" not in joined
    assert "de minimis" not in joined.lower() or "section 321" in joined.lower()
    assert "tariff rates" in joined
    assert "section 321 de-minimis" in joined.lower()


def test_build_cluster_defaults_to_the_vocab_defaults_when_none_given():
    """Existing callers that never pass vocab get Vocab()'s own defaults
    (generic "tax rates" / "De-minimis threshold" wording) rather than a
    hardcoded "VAT" — this is the same generalisation DutyPricing itself now
    gets unless its own vocab overrides these two words specifically."""
    cluster = build_cluster("x", _KE, "Electronics")
    joined = " | ".join(cluster)
    assert "tax rates" in joined
    assert "de-minimis" in joined.lower()
    assert "VAT" not in joined


def test_subject_line_uses_vocab_charge_list():
    from app.sites import Vocab

    vocab = Vocab(charge_names=("duty", "MPF", "HMF"), rate_noun="tariff rates")
    from app.generation.research import _subject_line

    line = _subject_line("", "Electronics", "", vocab)
    assert "duty, MPF or HMF" in line
    assert "tariff rates" in line
    assert "VAT" not in line
