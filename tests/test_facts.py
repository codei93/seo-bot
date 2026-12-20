"""Offline tests for the uniform facts layer (`app/facts.py`)."""

import copy
import json
from datetime import datetime, timezone

import pytest

from app import facts as facts_mod
from app.facts import DataError, empty_data, load_data, parse_data
from app.generation import keywords as kw
from helpers import make_site, sample_data, sample_raw


def _parse(raw):
    return parse_data(raw, "dutypricing")


# ── Typed views ──────────────────────────────────────────────────────────────


def test_typed_accessors_build_the_pipeline_models():
    data = sample_data()
    ke = data.countries()[0]
    assert (ke.id, ke.name, ke.code, ke.currency_code, ke.de_minimis_usd) == (
        "ke", "Kenya", "KE", "KES", 100.0,
    )
    assert [c.slug for c in data.categories()] == ["clothing", "electronics"]
    ali = data.providers()[0]
    assert (ali.id, ali.name, ali.base_url) == ("aliexpress", "AliExpress", "https://aliexpress.com")


def test_country_defaults_when_attrs_are_missing():
    raw = sample_raw()
    raw["axes"]["country"] = [{"key": "tz", "name": "Tanzania"}]
    raw["facts"] = []
    raw["posts"] = []
    tz = _parse(raw).countries()[0]
    assert (tz.code, tz.currency_code, tz.de_minimis_usd) == ("TZ", "", 0.0)


def test_a_site_with_no_axes_is_valid():
    raw = {"schema": 1, "facts": [{"scope": {}, "label": "Pricing", "text": "Plans start at $9."}]}
    data = _parse(raw)
    assert data.countries() == [] and data.categories() == [] and data.providers() == []
    assert [f.text for f in data.facts_for({})] == ["Plans start at $9."]


def test_find_matches_key_name_or_code_case_insensitively():
    data = sample_data()
    assert data.find("country", "KE").key == "ke"
    assert data.find("country", "kenya").key == "ke"
    assert data.find("country", "Ke").key == "ke"
    assert data.find("country", "Atlantis") is None
    assert data.find("nope", "x") is None


# ── facts_for ────────────────────────────────────────────────────────────────


def test_facts_for_exact_returns_one_rate_line():
    data = sample_data()
    found = data.facts_for({"country": "ke", "category": "electronics"}, exact=True)
    assert [f.text for f in found] == ["0% import duty, 16% VAT, 0% excise, 4.5% levy"]


def test_facts_for_does_not_leak_between_countries():
    data = sample_data()
    found = data.facts_for({"country": "ng", "category": "electronics"}, exact=True)
    assert [f.text for f in found] == ["20% import duty, 7.5% VAT, 0% excise, 0% levy"]
    assert data.facts_for({"country": "ng", "category": "clothing"}, exact=True) == []


def test_general_facts_apply_everywhere_but_scoped_facts_need_their_axes():
    raw = sample_raw()
    raw["facts"].append({"scope": {}, "label": "About", "text": "General fact."})
    data = _parse(raw)
    # Default (non-exact) semantics: a fact applies when all its axes are in the request.
    ke_elec = data.facts_for({"country": "ke", "category": "electronics"})
    assert {f.text for f in ke_elec} == {
        "0% import duty, 16% VAT, 0% excise, 4.5% levy", "General fact.",
    }
    assert [f.text for f in data.facts_for({})] == ["General fact."]  # nothing scoped leaks in
    assert [f.text for f in data.facts_for({"country": "ke"})] == ["General fact."]


# ── Pipeline context from facts ──────────────────────────────────────────────


def test_build_context_formats_rate_lines_as_before():
    """The facts-driven context reproduces the old tax_rates line format exactly."""
    data = sample_data()
    ctx = kw.build_context(data.countries()[0], data.categories(), data)
    assert ctx.rate_lines == [
        "- Clothing: 25% import duty, 16% VAT, 0% excise, 4.5% levy",
        "- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy",
    ]
    assert ctx.category_names == ["Clothing", "Electronics"]


def test_build_context_only_offers_categories_with_facts():
    data = sample_data()
    ng = data.countries()[1]
    ctx = kw.build_context(ng, data.categories(), data)
    assert ctx.category_names == ["Electronics"]  # Nigeria has no clothing rate
    assert ctx.rate_lines == ["- Electronics: 20% import duty, 7.5% VAT, 0% excise, 0% levy"]


# ── Freshness ────────────────────────────────────────────────────────────────


def test_age_and_stale_warning():
    data = sample_data()  # generated 2026-12-01
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert data.age_days(now) == pytest.approx(9.67, abs=0.1)
    assert data.stale_warning(now) is None
    late = datetime(2027, 2, 1, tzinfo=timezone.utc)
    assert "days old" in data.stale_warning(late)


def test_age_is_none_without_a_timestamp():
    assert empty_data().age_days() is None
    assert empty_data().stale_warning() is None
    raw = sample_raw()
    raw["generated_at"] = "not a date"
    assert _parse(raw).age_days() is None


def test_z_suffix_timestamps_parse():
    raw = sample_raw()
    raw["generated_at"] = "2026-12-01T08:00:00Z"
    assert _parse(raw).age_days(datetime(2026, 12, 2, 8, tzinfo=timezone.utc)) == pytest.approx(1.0)


# ── Posts ────────────────────────────────────────────────────────────────────


def test_posts_load_newest_first():
    slugs = [p.slug for p in sample_data().posts]
    assert slugs == ["kenya-phones", "nigeria-phones", "kenya-laptops", "aliexpress-duty"]


# ── Validation ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda r: r.update(schema=2), "unsupported schema"),
        (lambda r: r.pop("schema"), "unsupported schema"),
        (lambda r: r.update(site="other"), "not 'dutypricing'"),
        (lambda r: r["axes"]["country"].append({"key": "ke", "name": "Dup"}), "duplicate key"),
        (lambda r: r["axes"]["country"].append({"key": "", "name": "X"}), "non-empty key"),
        (lambda r: r["axes"].update(country="nope"), "must be a list"),
        (lambda r: r["facts"].append({"scope": {}, "text": "  "}), "non-empty text"),
        (lambda r: r["facts"].append({"scope": {"country": "zz"}, "text": "x"}), "unknown country key 'zz'"),
        (lambda r: r["facts"].append({"scope": {"country": 5}, "text": "x"}), "scope must map"),
        (lambda r: r["posts"].append({"slug": "s", "title": "", "url": "u"}), "slug, title and url"),
        (lambda r: r["axes"]["country"][0]["attrs"].update(de_minimis_usd="lots"), "non-numeric"),
    ],
)
def test_invalid_data_is_rejected_with_a_clear_message(mutate, message):
    raw = copy.deepcopy(sample_raw())
    mutate(raw)
    with pytest.raises(DataError, match=message):
        _parse(raw)


def test_top_level_must_be_an_object():
    with pytest.raises(DataError, match="JSON object"):
        _parse([])


# ── Loading from disk ────────────────────────────────────────────────────────


def test_load_data_reads_the_sites_file(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(sample_raw()))
    site = make_site(about_file_path=str(path))
    assert load_data(site).site_id == "dutypricing"


def test_load_data_reads_a_remote_facts_file(monkeypatch):
    """about_file_path can be an http(s) URL, not just a local path."""
    import app.facts as facts_module

    monkeypatch.setattr(
        facts_module, "fetch_text",
        lambda location, **kw: json.dumps(sample_raw()) if location == "https://cdn.test/data.json" else "",
    )
    site = make_site(about_file_path="https://cdn.test/data.json")
    assert load_data(site).site_id == "dutypricing"


def test_no_about_file_path_says_how_to_create_it(tmp_path):
    exported = make_site(about_file_path="", data_source="dutypricing-supabase")
    with pytest.raises(DataError, match="python -m app.export_data --site dutypricing"):
        load_data(exported)
    by_hand = make_site(id="acme", about_file_path="", data_source="")
    with pytest.raises(DataError, match="by hand"):
        load_data(by_hand)


def test_missing_data_file_also_repeats_the_how_to_create_it_guidance(tmp_path):
    """about_file_path IS set, but nothing has exported to it yet — the common
    first-run case — should still point at the fix, not just say "can't read"."""
    missing_path = str(tmp_path / "does-not-exist.json")
    site = make_site(about_file_path=missing_path, data_source="dutypricing-supabase")
    with pytest.raises(DataError, match="python -m app.export_data --site dutypricing"):
        load_data(site)


def test_invalid_json_in_the_facts_file_is_a_clear_error(tmp_path):
    path = tmp_path / "data.json"
    path.write_text("{oops")
    with pytest.raises(DataError, match="Cannot parse"):
        load_data(make_site(about_file_path=str(path)))


def test_a_facts_path_that_cannot_be_read_is_a_clear_error(tmp_path):
    """The path exists but isn't a file (e.g. a directory) — a read failure,
    distinct from the file-is-missing case above."""
    with pytest.raises(DataError, match="Cannot read"):
        load_data(make_site(about_file_path=str(tmp_path)))


def test_schema_constant_matches_the_docs():
    assert facts_mod.SCHEMA_VERSION == 1
