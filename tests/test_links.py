"""Offline tests for internal/external link building and validation.

Internal links come from the site profile (`site.json`) and the posts listed in
its `data.json`; the external allow-list points at the fixture `sources.md`.
"""

from dataclasses import replace

from app.facts import empty_data
from app.generation import links as links_mod
from app.generation.references import Refs
from app.models import Country, Provider
from helpers import FIXTURES, fixture_ref_locations, make_site, sample_data

_SITE = make_site()
_DATA = sample_data()
_KE = Country(id="ke", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)
_ALI = Provider(id="aliexpress", name="AliExpress", base_url="https://aliexpress.com")


def test_internal_links_always_yield_at_least_three():
    """Even with no related posts, home + blog index + country are present."""
    out = links_mod.build_internal_links(_SITE, empty_data(), _KE)
    urls = [l.url for l in out]
    assert "https://dutypricing.com/en" in urls
    assert "https://dutypricing.com/en/blog" in urls
    assert "https://dutypricing.com/en/ke" in urls
    assert len(out) >= 3


def test_internal_links_use_the_sites_anchors():
    out = links_mod.build_internal_links(_SITE, empty_data(), _KE)
    anchors = {l.url: l.suggested_anchor for l in out}
    assert anchors["https://dutypricing.com/en"] == "DutyPricing import duty calculator"
    assert anchors["https://dutypricing.com/en/blog"] == "import duty guides"
    assert anchors["https://dutypricing.com/en/ke"] == "Kenya import duty calculator"


def test_internal_links_include_related_and_exclude_current():
    out = links_mod.build_internal_links(_SITE, _DATA, _KE, current_slug="kenya-laptops")
    urls = [l.url for l in out]
    assert "https://dutypricing.com/en/blog/kenya-phones" in urls
    assert "https://dutypricing.com/en/blog/kenya-laptops" not in urls


def test_related_posts_match_the_countrys_posts_only():
    """A Kenya post never links a Nigeria post or a marketplace post."""
    urls = [l.url for l in links_mod.build_internal_links(_SITE, _DATA, _KE)]
    assert "https://dutypricing.com/en/blog/nigeria-phones" not in urls
    assert "https://dutypricing.com/en/blog/aliexpress-duty" not in urls


def test_related_posts_are_newest_first_and_capped_at_three():
    many = [
        {"slug": f"p{i}", "title": f"Post {i}", "url": f"https://dutypricing.com/en/blog/p{i}",
         "scope": {"country": "ke"}, "published_at": f"2026-10-0{i}T00:00:00+00:00"}
        for i in range(1, 6)
    ]
    from app.facts import parse_data
    from helpers import sample_raw
    raw = sample_raw()
    raw["posts"] = many
    data = parse_data(raw, "dutypricing")
    out = links_mod.build_internal_links(_SITE, data, _KE)
    related = [l.url for l in out if "/blog/p" in l.url]
    assert related == [f"https://dutypricing.com/en/blog/p{i}" for i in (5, 4, 3)]


def test_provider_only_post_links_posts_about_that_provider():
    out = links_mod.build_internal_links(_SITE, _DATA, None, provider=_ALI)
    urls = [l.url for l in out]
    assert "https://dutypricing.com/en/blog/aliexpress-duty" in urls
    assert "https://dutypricing.com/en/blog/kenya-phones" not in urls


def test_internal_links_skip_country_page_when_no_country():
    """There is no provider page on the site, so only home + blog are static."""
    out = links_mod.build_internal_links(_SITE, empty_data(), None, provider=_ALI)
    urls = [l.url for l in out]
    assert urls == ["https://dutypricing.com/en", "https://dutypricing.com/en/blog"]


def test_no_country_page_link_when_the_site_has_none():
    site = replace(_SITE, pages={})
    urls = [l.url for l in links_mod.build_internal_links(site, empty_data(), _KE)]
    assert "https://dutypricing.com/en/ke" not in urls


def test_links_follow_the_site_not_a_hardcoded_domain():
    site = replace(_SITE, base_url="https://acme.example", home_anchor="Acme home")
    out = links_mod.build_internal_links(site, empty_data(), None, provider=_ALI)
    assert out[0].url == "https://acme.example"
    assert out[0].suggested_anchor == "Acme home"
    assert out[1].url == "https://acme.example/blog"


def test_build_links_combines_internal_and_external():
    refs = Refs(fixture_ref_locations())
    ctx = links_mod.build_links(_SITE, empty_data(), _KE, "Electronics", refs=refs)
    assert len(ctx.internal) >= 3
    assert len(ctx.external) >= 1
    assert any("kra.go.ke" in l.url for l in ctx.external)
    # allowed_urls is the union, used by the validator.
    assert "https://dutypricing.com/en" in ctx.allowed_urls()


def test_external_links_fall_back_to_global_without_country():
    """A cross-country post cites the global authorities, not one revenue body."""
    refs = Refs(fixture_ref_locations())
    ctx = links_mod.build_links(_SITE, empty_data(), None, None, refs=refs, provider=_ALI)
    assert len(ctx.external) >= 1
    # The Kenya-specific source must not be picked for a country-less post.
    assert not any("kra.go.ke" in l.url for l in ctx.external)


def test_validate_links_strips_disallowed():
    allowed = {"https://dutypricing.com/en", "https://www.kra.go.ke"}
    content = (
        "Use [the calculator](https://dutypricing.com/en), cite "
        "[KRA](https://www.kra.go.ke), but not [spam](https://spam.example)."
    )
    cleaned, stripped = links_mod.validate_links(content, allowed)
    assert stripped == 1
    assert "spam.example" not in cleaned
    assert "spam" in cleaned  # anchor kept as plain text
    assert "https://dutypricing.com/en" in cleaned
    assert "https://www.kra.go.ke" in cleaned


def test_count_links_splits_internal_vs_external():
    allowed = {"https://dutypricing.com/en/blog/x", "https://www.wto.org"}
    content = (
        "[a](https://dutypricing.com/en/blog/x) and [b](https://www.wto.org) "
        "and [c](https://nope.example)"
    )
    n_int, n_ext = links_mod.count_links(content, allowed, "https://dutypricing.com/en")
    assert n_int == 1
    assert n_ext == 1
