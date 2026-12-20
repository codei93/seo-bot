"""Offline tests for the DutyPricing exporter (`app/export_data.py`).

The pure `build_dutypricing_data` is fed database-shaped rows and its output is
checked both structurally and by round-tripping through the loader and the
context builder — so the exported file is guaranteed to produce exactly the rate
lines the old direct-from-Supabase path did.
"""

import json

import pytest
from datetime import datetime, timezone

from app import export_data
from app.export_data import build_dutypricing_data, provider_key, rate_text, write_data
from app.facts import parse_data
from app.generation import keywords as kw
from app.models import Category, Country, Provider, TaxRate
from helpers import make_site

_SITE = make_site()
_NOW = datetime(2026, 12, 12, 8, 30, 45, 123456, tzinfo=timezone.utc)

_KE = Country(id="uuid-ke", name="Kenya", code="KE", currency_code="KES",
              de_minimis_usd=100.0, description="East Africa hub")
_NG = Country(id="uuid-ng", name="Nigeria", code="NG", currency_code="NGN", de_minimis_usd=0.0)
_ELEC = Category(id="uuid-elec", name="Electronics", slug="electronics")
_CLOTH = Category(id="uuid-cloth", name="Clothing", slug="clothing")
_ALI = Provider(id="uuid-ali", name="AliExpress", base_url="https://www.aliexpress.com")
_AMZ = Provider(id="uuid-amz", name="Amazon US", base_url="https://www.amazon.com")
_RATES = [
    TaxRate("uuid-ng", "uuid-elec", 20, 7.5, 0, 0),
    TaxRate("uuid-ke", "uuid-elec", 0, 16, 0, 4.5),
    TaxRate("uuid-ke", "uuid-cloth", 25, 16, 0, 4.5),
    TaxRate("uuid-inactive", "uuid-elec", 5, 5, 5, 5),   # country not exported -> skipped
    TaxRate("uuid-ke", "uuid-gone", 9, 9, 9, 9),          # category not exported -> skipped
]
_POSTS = [
    {"slug": "kenya-phones", "title": "Phones in Kenya", "published_at": "2026-11-20T00:00:00+00:00",
     "country_id": "uuid-ke", "category_id": "uuid-elec", "provider_id": None},
    {"slug": "kenya-phones", "title": "Duplicate slug", "published_at": "2026-11-19T00:00:00+00:00",
     "country_id": "uuid-ke", "category_id": None, "provider_id": None},
    {"slug": "ali-duty", "title": "AliExpress duty", "published_at": "2026-11-05T00:00:00+00:00",
     "country_id": None, "category_id": None, "provider_id": "uuid-ali"},
    {"slug": "", "title": "No slug", "published_at": "", "country_id": None,
     "category_id": None, "provider_id": None},
]


def _build():
    return build_dutypricing_data(
        _SITE, [_KE, _NG], [_CLOTH, _ELEC], [_ALI, _AMZ], _RATES, _POSTS, now=_NOW
    )


def test_keys_are_readable_and_database_ids_never_leak():
    data = _build()
    assert [e["key"] for e in data["axes"]["country"]] == ["ke", "ng"]
    assert [e["key"] for e in data["axes"]["category"]] == ["clothing", "electronics"]
    assert [e["key"] for e in data["axes"]["provider"]] == ["aliexpress", "amazon-us"]
    assert "uuid" not in json.dumps(data)


def test_country_attrs_carry_the_columns_and_drop_nulls():
    ke = _build()["axes"]["country"][0]
    assert ke["attrs"] == {
        "code": "KE", "currency_code": "KES", "de_minimis_usd": 100.0,
        "description": "East Africa hub",
    }
    assert _build()["axes"]["provider"][0]["attrs"] == {"url": "https://www.aliexpress.com"}


def test_rate_text_matches_the_old_line_format():
    assert rate_text(TaxRate("c", "k", 25, 16, 0, 4.5)) == "25% import duty, 16% VAT, 0% excise, 4.5% levy"
    assert rate_text(TaxRate("c", "k", 12.0, 7.50, 1.25, 0)) == "12% import duty, 7.5% VAT, 1.25% excise, 0% levy"


def test_facts_cover_only_exported_entities_and_are_sorted():
    facts = _build()["facts"]
    assert [(f["scope"]["country"], f["scope"]["category"]) for f in facts] == [
        ("ke", "clothing"), ("ke", "electronics"), ("ng", "electronics"),
    ]
    first = facts[0]
    assert first["label"] == "Clothing"
    assert first["text"] == "25% import duty, 16% VAT, 0% excise, 4.5% levy"
    assert first["source"] == "DutyPricing database (tax_rates)"
    assert first["updated"] == "2026-12-12"


def test_posts_get_urls_scopes_and_are_deduplicated():
    posts = _build()["posts"]
    assert [p["slug"] for p in posts] == ["kenya-phones", "ali-duty"]
    assert posts[0]["url"] == "https://dutypricing.com/en/blog/kenya-phones"
    assert posts[0]["scope"] == {"country": "ke", "category": "electronics"}
    assert posts[1]["scope"] == {"provider": "aliexpress"}


def test_header_fields():
    data = _build()
    assert data["schema"] == 1 and data["site"] == "dutypricing"
    assert data["generated_at"] == "2026-12-12T08:30:45+00:00"  # microseconds dropped


def test_output_round_trips_through_the_loader_and_context_builder():
    """The exported file yields exactly the rate lines the old DB path produced."""
    data = parse_data(_build(), "dutypricing")
    ke = next(c for c in data.countries() if c.code == "KE")
    ctx = kw.build_context(ke, data.categories(), data)
    assert ctx.rate_lines == [
        "- Clothing: 25% import duty, 16% VAT, 0% excise, 4.5% levy",
        "- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy",
    ]
    assert [p.slug for p in data.posts] == ["kenya-phones", "ali-duty"]


def test_provider_key_is_a_slug():
    assert provider_key("AliExpress") == "aliexpress"
    assert provider_key("Amazon US") == "amazon-us"


def test_write_data_is_atomic_pretty_json(tmp_path):
    target = tmp_path / "data.json"
    write_data(str(target), {"schema": 1, "note": "é"})
    assert target.read_text(encoding="utf-8") == '{\n  "schema": 1,\n  "note": "é"\n}\n'
    assert not (tmp_path / "data.json.tmp").exists()


def test_write_data_refuses_a_remote_location():
    """This exporter writes local files only; a URL location needs a clear error."""
    with pytest.raises(RuntimeError, match="writes local files only"):
        write_data("https://cdn.test/data.json", {"schema": 1})


def test_dutypricing_has_a_registered_exporter():
    assert "dutypricing-supabase" in export_data.EXPORTERS


def test_a_site_without_an_exporter_is_told_so(monkeypatch, capsys):
    site = make_site(id="acme", data_source="")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setattr(export_data.store, "ensure_schema", lambda engine: None)
    monkeypatch.setattr(export_data, "resolve_site", lambda engine, _id: site)
    assert export_data.main(["--site", "acme"]) == 1
    assert "maintained by hand" in capsys.readouterr().out


def test_a_site_with_no_about_file_path_is_told_so(monkeypatch, capsys):
    site = make_site(id="dutypricing", data_source="dutypricing-supabase", about_file_path="")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setattr(export_data.store, "ensure_schema", lambda engine: None)
    monkeypatch.setattr(export_data, "resolve_site", lambda engine, _id: site)
    assert export_data.main(["--site", "dutypricing"]) == 1
    assert "about_file_path" in capsys.readouterr().out
