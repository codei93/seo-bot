"""Offline tests for the site-profile loader (`app/sites.py`)."""

import json

import pytest

from app import sites
from app.sites import SiteError, list_sites, load_site, resolve_site


def _write(root, site_id="acme", **overrides):
    raw = {
        "id": site_id,
        "name": "Acme",
        "base_url": "https://acme.example/",
        "intro": "You write for Acme.",
        "topic_scope": "Only about anvils.",
    }
    raw.update(overrides)
    folder = root / site_id
    folder.mkdir(parents=True)
    (folder / "site.json").write_text(json.dumps(raw), encoding="utf-8")
    return folder


# ── Loading ──────────────────────────────────────────────────────────────────


def test_minimal_site_loads_with_sensible_defaults(tmp_path):
    _write(tmp_path)
    site = load_site("acme", tmp_path)
    assert site.name == "Acme"
    assert site.author == "Acme"            # defaults to the name
    assert site.cta == "Acme"
    assert site.base_url == "https://acme.example"  # trailing slash trimmed
    assert site.home_anchor == "Acme"
    assert site.blog_url() == "https://acme.example/blog"
    assert site.post_url("hello") == "https://acme.example/blog/hello"
    assert site.pages == {} and site.image_fallbacks == ()
    assert site.references_dir == tmp_path / "acme" / "references"
    assert site.data_path == tmp_path / "acme" / "data.json"


def test_full_site_fields_are_read(tmp_path):
    _write(
        tmp_path,
        author="Acme Team", cta="the Acme tool", image_fallbacks=["anvil", " forge "],
        links={
            "home_anchor": "Acme home",
            "blog": {"path": "/journal", "anchor": "our journal"},
            "post_path": "/journal/{slug}",
            "pages": {"country": {"path": "/c/{key}", "anchor": "{name} guide"}},
        },
        api={"url": "https://acme.example/api/posts/"},
        data_source="acme-source",
    )
    site = load_site("acme", tmp_path)
    assert site.author == "Acme Team" and site.cta == "the Acme tool"
    assert site.image_fallbacks == ("anvil", "forge")
    assert site.post_url("x") == "https://acme.example/journal/x"
    assert site.page_link("country", "ke", "Kenya") == ("https://acme.example/c/ke", "Kenya guide")
    assert site.page_link("category", "x", "X") is None
    assert site.api_url == "https://acme.example/api/posts"
    assert site.data_source == "acme-source"


def test_missing_required_fields_are_all_named(tmp_path):
    _write(tmp_path, intro="", topic_scope="")
    with pytest.raises(SiteError) as exc:
        load_site("acme", tmp_path)
    assert "intro" in str(exc.value) and "topic_scope" in str(exc.value)


def test_id_must_match_the_folder(tmp_path):
    folder = _write(tmp_path, "acme")
    raw = json.loads((folder / "site.json").read_text())
    raw["id"] = "other"
    (folder / "site.json").write_text(json.dumps(raw))
    with pytest.raises(SiteError, match="must match its folder"):
        load_site("acme", tmp_path)


def test_post_path_must_contain_slug(tmp_path):
    _write(tmp_path, links={"post_path": "/blog/post"})
    with pytest.raises(SiteError, match="slug"):
        load_site("acme", tmp_path)


def test_unknown_site_lists_what_exists(tmp_path):
    _write(tmp_path, "acme")
    with pytest.raises(SiteError, match="Available: acme"):
        load_site("nope", tmp_path)


def test_invalid_json_is_a_clear_error(tmp_path):
    folder = tmp_path / "acme"
    folder.mkdir()
    (folder / "site.json").write_text("{not json")
    with pytest.raises(SiteError, match="Cannot read"):
        load_site("acme", tmp_path)


def test_bad_page_definition_is_rejected(tmp_path):
    _write(tmp_path, links={"pages": {"country": {"path": "/x"}}})
    with pytest.raises(SiteError, match="path and an anchor"):
        load_site("acme", tmp_path)


# ── Choosing a site ──────────────────────────────────────────────────────────


def test_list_sites_ignores_folders_without_site_json(tmp_path):
    _write(tmp_path, "b")
    _write(tmp_path, "a")
    (tmp_path / "junk").mkdir()
    assert list_sites(tmp_path) == ["a", "b"]


def test_resolve_picks_the_only_site(tmp_path):
    _write(tmp_path, "acme")
    assert resolve_site(None, tmp_path).id == "acme"


def test_resolve_requires_a_choice_when_several_exist(tmp_path):
    _write(tmp_path, "a")
    _write(tmp_path, "b")
    with pytest.raises(SiteError, match="pass --site"):
        resolve_site(None, tmp_path)
    assert resolve_site("b", tmp_path).id == "b"


def test_resolve_with_no_sites_explains(tmp_path):
    with pytest.raises(SiteError, match="No sites configured"):
        resolve_site(None, tmp_path)


def test_default_root_is_looked_up_at_call_time(tmp_path, monkeypatch):
    _write(tmp_path, "acme")
    monkeypatch.setattr(sites, "SITES_DIR", tmp_path)
    assert resolve_site(None).id == "acme"


# ── API settings come from the environment ───────────────────────────────────


def test_api_token_and_url_override_come_from_env(tmp_path, monkeypatch):
    _write(tmp_path, "my-site", api={"url": "https://acme.example/api"})
    site = load_site("my-site", tmp_path)
    assert site.env_prefix == "MY_SITE"

    monkeypatch.delenv("MY_SITE_API_URL", raising=False)
    monkeypatch.delenv("MY_SITE_API_TOKEN", raising=False)
    assert site.resolved_api_url() == "https://acme.example/api"
    assert site.api_token() == ""
    assert "MY_SITE_API_TOKEN" in site.api_problem()

    monkeypatch.setenv("MY_SITE_API_URL", "http://localhost:3000/api/")
    monkeypatch.setenv("MY_SITE_API_TOKEN", " secret ")
    assert site.resolved_api_url() == "http://localhost:3000/api"
    assert site.api_token() == "secret"
    assert site.api_problem() is None
    site.require_api()  # does not raise


def test_missing_url_and_token_are_both_reported(tmp_path, monkeypatch):
    _write(tmp_path)  # no api.url
    site = load_site("acme", tmp_path)
    monkeypatch.delenv("ACME_API_URL", raising=False)
    monkeypatch.delenv("ACME_API_TOKEN", raising=False)
    with pytest.raises(SiteError) as exc:
        site.require_api()
    assert "api.url" in str(exc.value) and "ACME_API_TOKEN" in str(exc.value)


def test_the_real_dutypricing_site_json_is_valid():
    """The committed profile must load and carry the settings the pipeline relies on."""
    site = load_site("dutypricing")
    assert site.name == "DutyPricing"
    assert site.base_url == "https://dutypricing.com/en"
    assert site.post_url("x") == "https://dutypricing.com/en/blog/x"
    assert site.page_link("country", "ke", "Kenya")[0] == "https://dutypricing.com/en/ke"
    assert site.cta == "the DutyPricing calculator"
    assert site.data_source == "dutypricing-supabase"
    assert site.references_dir.is_dir()


# ── Vocab (per-site terminology) ─────────────────────────────────────────────


def test_vocab_defaults_match_the_original_hardcoded_wording(tmp_path):
    """A site with no vocab block gets the same words the prompt used to hard-code."""
    _write(tmp_path)
    v = load_site("acme", tmp_path).vocab
    assert v.rate_noun == "tax rates"
    assert v.charge_names == ("duty", "VAT", "excise", "levy")
    assert v.charge_list == "duty, VAT, excise or levy"
    assert v.formula_name == "landed-cost formula"
    assert v.formula_adjective == "landed-cost"
    assert v.threshold_label == "De-minimis threshold"
    assert v.no_threshold_label == "no de-minimis relief"


def test_vocab_is_fully_overridable(tmp_path):
    _write(tmp_path, vocab={
        "rate_noun": "levy schedule",
        "charge_names": ["tariff", "GST"],
        "formula_name": "all-in cost formula",
        "threshold_label": "Exemption limit",
        "no_threshold_label": "no exemption",
        "image_topic": "shipping and freight",
        "image_bad_example": "a single crate",
    })
    v = load_site("acme", tmp_path).vocab
    assert v.rate_noun == "levy schedule"
    assert v.charge_names == ("tariff", "GST")
    assert v.charge_list == "tariff or GST"
    assert v.formula_name == "all-in cost formula"
    assert v.formula_adjective == "all-in cost"
    assert v.threshold_label == "Exemption limit"
    assert v.image_topic == "shipping and freight"


def test_vocab_partial_override_keeps_other_defaults(tmp_path):
    _write(tmp_path, vocab={"rate_noun": "fee schedule"})
    v = load_site("acme", tmp_path).vocab
    assert v.rate_noun == "fee schedule"
    assert v.formula_name == "landed-cost formula"   # untouched default


def test_vocab_must_be_an_object(tmp_path):
    _write(tmp_path, vocab="nope")
    with pytest.raises(SiteError, match="vocab must be an object"):
        load_site("acme", tmp_path)


def test_vocab_charge_names_must_be_a_list_of_strings(tmp_path):
    _write(tmp_path, vocab={"charge_names": "duty"})
    with pytest.raises(SiteError, match="charge_names must be a list"):
        load_site("acme", tmp_path)


def test_charge_list_formats_one_two_and_many():
    from app.sites import Vocab
    assert Vocab(charge_names=()).charge_list == "any"
    assert Vocab(charge_names=("duty",)).charge_list == "duty"
    assert Vocab(charge_names=("duty", "VAT")).charge_list == "duty or VAT"
    assert Vocab(charge_names=("a", "b", "c")).charge_list == "a, b or c"


def test_real_dutypricing_site_sets_vocab_explicitly():
    """Everything about this site's voice lives in its own folder, not in code."""
    site = load_site("dutypricing")
    assert site.vocab.rate_noun == "tax rates"
    assert site.vocab.charge_names == ("duty", "VAT", "excise", "levy")
