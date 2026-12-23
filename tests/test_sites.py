"""Offline tests for the site-profile loader (`app/sites.py`), now backed by
the bot's own database (`app/store.py`) instead of a `site.json` file.

Uses an in-memory SQLite engine per test (via `app.store`, not a real MySQL
server — see `app/store.py`'s docstring for why that's a faithful stand-in).
"""

import pytest

from app import store
from app.sites import SiteError, Vocab, list_sites, load_site, resolve_site


def _engine():
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    return engine


def _seed(engine, slug="acme", **overrides):
    fields = dict(
        name="Acme", author="Acme", base_url="https://acme.example/",
        intro="You write for Acme.", topic_scope="Only about anvils.",
        cta=None, image_fallbacks=None, links=None, vocab=None,
        api_url=None, api_token="", about_file_path=None, data_source=None,
    )
    fields.update(overrides)
    store.upsert_site(engine, slug, **fields)


# ── Loading ──────────────────────────────────────────────────────────────────


def test_minimal_site_loads_with_sensible_defaults():
    engine = _engine()
    _seed(engine)
    site = load_site(engine, "acme")
    assert site.name == "Acme"
    assert site.author == "Acme"            # defaults to the name
    assert site.cta == "Acme"
    assert site.base_url == "https://acme.example"  # trailing slash trimmed
    assert site.home_anchor == "Acme"
    assert site.blog_url() == "https://acme.example/blog"
    assert site.post_url("hello") == "https://acme.example/blog/hello"
    assert site.pages == {} and site.image_fallbacks == ()
    assert site.reference_paths == {}
    assert site.about_file_path == ""
    assert site.vocab == Vocab()


def test_full_site_fields_are_read():
    engine = _engine()
    _seed(
        engine,
        author="Acme Team", cta="the Acme tool", image_fallbacks=["anvil", " forge "],
        links={
            "home_anchor": "Acme home",
            "blog": {"path": "/journal", "anchor": "our journal"},
            "post_path": "/journal/{slug}",
            "pages": {"country": {"path": "/c/{key}", "anchor": "{name} guide"}},
        },
        api_url="https://acme.example/api/posts/",
        api_token=" secret ",
        about_file_path="/data/acme.json",
        data_source="acme-source",
    )
    site = load_site(engine, "acme")
    assert site.author == "Acme Team" and site.cta == "the Acme tool"
    assert site.image_fallbacks == ("anvil", "forge")
    assert site.post_url("x") == "https://acme.example/journal/x"
    assert site.page_link("country", "ke", "Kenya") == ("https://acme.example/c/ke", "Kenya guide")
    assert site.page_link("category", "x", "X") is None
    assert site.api_url == "https://acme.example/api/posts"
    assert site.api_token == "secret"
    assert site.data_source == "acme-source"
    assert site.about_file_path == "/data/acme.json"


def test_reference_paths_come_from_site_references_rows():
    engine = _engine()
    _seed(engine)
    store.set_reference(engine, "acme", "voice", "/files/acme-voice.md")
    store.set_reference(engine, "acme", "sources", "https://cdn.test/acme-sources.md")
    site = load_site(engine, "acme")
    assert site.reference_paths == {
        "voice": "/files/acme-voice.md",
        "sources": "https://cdn.test/acme-sources.md",
    }


def test_setting_a_reference_twice_updates_rather_than_duplicates():
    engine = _engine()
    _seed(engine)
    store.set_reference(engine, "acme", "voice", "/files/v1.md")
    store.set_reference(engine, "acme", "voice", "/files/v2.md")
    assert load_site(engine, "acme").reference_paths == {"voice": "/files/v2.md"}


def test_missing_required_fields_are_all_named():
    engine = _engine()
    _seed(engine, intro="", topic_scope="")
    with pytest.raises(SiteError) as exc:
        load_site(engine, "acme")
    assert "intro" in str(exc.value) and "topic_scope" in str(exc.value)


def test_post_path_must_contain_slug():
    engine = _engine()
    _seed(engine, links={"post_path": "/blog/post"})
    with pytest.raises(SiteError, match="slug"):
        load_site(engine, "acme")


def test_unknown_site_lists_what_exists():
    engine = _engine()
    _seed(engine, "acme")
    with pytest.raises(SiteError, match="Available: acme"):
        load_site(engine, "nope")


def test_bad_page_definition_is_rejected():
    engine = _engine()
    _seed(engine, links={"pages": {"country": {"path": "/x"}}})
    with pytest.raises(SiteError, match="path and an anchor"):
        load_site(engine, "acme")


def test_bad_image_fallbacks_type_is_rejected():
    engine = _engine()
    _seed(engine, image_fallbacks="not-a-list")
    with pytest.raises(SiteError, match="image_fallbacks must be a list"):
        load_site(engine, "acme")


def test_slug_must_be_lowercase_and_match_pattern():
    """Even if a bad slug somehow got into the table, loading it is rejected."""
    engine = _engine()
    with engine.begin() as conn:
        import sqlalchemy as sa
        conn.execute(sa.insert(store.sites).values(
            slug="Not Valid!", name="x", author="x", base_url="https://x",
            intro="x", topic_scope="x",
        ))
    with pytest.raises(SiteError, match="lowercase"):
        load_site(engine, "Not Valid!")


# ── Choosing a site ──────────────────────────────────────────────────────────


def test_list_sites_sorted():
    engine = _engine()
    _seed(engine, "b")
    _seed(engine, "a")
    assert list_sites(engine) == ["a", "b"]


def test_resolve_picks_the_only_site():
    engine = _engine()
    _seed(engine, "acme")
    assert resolve_site(engine, None).id == "acme"


def test_resolve_requires_a_choice_when_several_exist():
    engine = _engine()
    _seed(engine, "a")
    _seed(engine, "b")
    with pytest.raises(SiteError, match="pass --site"):
        resolve_site(engine, None)
    assert resolve_site(engine, "b").id == "b"


def test_resolve_with_no_sites_explains():
    engine = _engine()
    with pytest.raises(SiteError, match="No sites configured"):
        resolve_site(engine, None)


# ── API settings (token from DB, URL overridable from env) ──────────────────


def test_api_token_comes_from_db_and_url_can_be_overridden(monkeypatch):
    engine = _engine()
    _seed(engine, "my-site", api_url="https://acme.example/api", api_token=" secret ")
    site = load_site(engine, "my-site")
    assert site.env_prefix == "MY_SITE"

    monkeypatch.delenv("MY_SITE_API_URL", raising=False)
    monkeypatch.setenv("MY_SITE_API_TOKEN", "env-token-must-be-ignored")
    assert site.resolved_api_url() == "https://acme.example/api"
    assert site.api_token == "secret"
    assert site.api_problem() is None
    site.require_api()  # does not raise

    monkeypatch.setenv("MY_SITE_API_URL", "http://localhost:3000/api/")
    assert site.resolved_api_url() == "http://localhost:3000/api"

    _seed(engine, "my-site", api_url="https://acme.example/api", api_token="")
    empty = load_site(engine, "my-site")
    assert empty.api_token == ""
    assert '"api_token"' in empty.api_problem()


def test_missing_url_and_token_are_both_reported(monkeypatch):
    engine = _engine()
    _seed(engine)  # no api_url, empty token
    site = load_site(engine, "acme")
    monkeypatch.delenv("ACME_API_URL", raising=False)
    monkeypatch.setenv("ACME_API_TOKEN", "env-token-must-be-ignored")
    with pytest.raises(SiteError) as exc:
        site.require_api()
    assert "api_url" in str(exc.value) and "api_token" in str(exc.value)


# ── Vocab (per-site terminology) ─────────────────────────────────────────────


def test_vocab_defaults_match_the_original_hardcoded_wording():
    """A site with no vocab set gets the same words the prompt used to hard-code."""
    engine = _engine()
    _seed(engine)
    v = load_site(engine, "acme").vocab
    assert v.rate_noun == "tax rates"
    assert v.charge_names == ("duty", "VAT", "excise", "levy")
    assert v.charge_list == "duty, VAT, excise or levy"
    assert v.formula_name == "landed-cost formula"
    assert v.formula_adjective == "landed-cost"
    assert v.threshold_label == "De-minimis threshold"
    assert v.no_threshold_label == "no de-minimis relief"


def test_vocab_is_fully_overridable():
    engine = _engine()
    _seed(engine, vocab={
        "rate_noun": "levy schedule",
        "charge_names": ["tariff", "GST"],
        "formula_name": "all-in cost formula",
        "threshold_label": "Exemption limit",
        "no_threshold_label": "no exemption",
        "image_topic": "shipping and freight",
        "image_bad_example": "a single crate",
    })
    v = load_site(engine, "acme").vocab
    assert v.rate_noun == "levy schedule"
    assert v.charge_names == ("tariff", "GST")
    assert v.charge_list == "tariff or GST"
    assert v.formula_name == "all-in cost formula"
    assert v.formula_adjective == "all-in cost"
    assert v.threshold_label == "Exemption limit"
    assert v.image_topic == "shipping and freight"


def test_vocab_partial_override_keeps_other_defaults():
    engine = _engine()
    _seed(engine, vocab={"rate_noun": "fee schedule"})
    v = load_site(engine, "acme").vocab
    assert v.rate_noun == "fee schedule"
    assert v.formula_name == "landed-cost formula"   # untouched default


def test_vocab_must_be_an_object():
    engine = _engine()
    _seed(engine, vocab="nope")
    with pytest.raises(SiteError, match="vocab must be an object"):
        load_site(engine, "acme")


def test_vocab_charge_names_must_be_a_list_of_strings():
    engine = _engine()
    _seed(engine, vocab={"charge_names": "duty"})
    with pytest.raises(SiteError, match="charge_names must be a list"):
        load_site(engine, "acme")


def test_charge_list_formats_one_two_and_many():
    assert Vocab(charge_names=()).charge_list == "any"
    assert Vocab(charge_names=("duty",)).charge_list == "duty"
    assert Vocab(charge_names=("duty", "VAT")).charge_list == "duty or VAT"
    assert Vocab(charge_names=("a", "b", "c")).charge_list == "a, b or c"


def test_real_dutypricing_site_matches_make_site():
    """The committed test fixture (helpers.seeded_engine) must load a site that
    matches what the rest of the test suite assumes `make_site()` represents."""
    from helpers import make_site, seeded_engine

    engine = seeded_engine()
    site = load_site(engine, "dutypricing")
    expected = make_site()
    assert site.name == expected.name
    assert site.base_url == expected.base_url
    assert site.post_url("x") == expected.post_url("x")
    assert site.vocab == expected.vocab
    assert site.reference_paths == expected.reference_paths
