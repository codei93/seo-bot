"""Shared test fixtures: a DutyPricing-shaped `Site` and a small `SiteData`.

Kept out of `conftest.py` so tests can import them by name (`from helpers import
make_site`). Nothing here touches the real `sites/` folder or the network.
"""

from pathlib import Path

from app.facts import SiteData, parse_data
from app.sites import PageLink, Site, Vocab

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def make_site(**overrides) -> Site:
    """A DutyPricing-shaped site whose references dir is `tests/fixtures/references`."""
    fields = dict(
        id="dutypricing",
        name="DutyPricing",
        author="DutyBridge",
        base_url="https://dutypricing.com/en",
        intro=(
            "You are the content writer for DutyPricing, a cross-border customs "
            "duty calculator for African countries."
        ),
        topic_scope=(
            "You write helpful, accurate SEO blog articles ONLY about importing "
            "goods and the taxes that apply: import duty, VAT, excise, levies, "
            "de-minimis thresholds, and total landed cost."
        ),
        cta="the DutyPricing calculator",
        image_fallbacks=("customs inspection cargo", "port container terminal"),
        home_anchor="DutyPricing import duty calculator",
        blog_path="/blog",
        blog_anchor="import duty guides",
        post_path="/blog/{slug}",
        pages={"country": PageLink(path="/{key}", anchor="{name} import duty calculator")},
        api_url="https://dutypricing.test/api/blog-posts",
        data_source="",
        vocab=Vocab(),
        dir=FIXTURES,
    )
    fields.update(overrides)
    return Site(**fields)


def sample_raw() -> dict:
    """A small valid data.json (Kenya + Nigeria, two categories, one marketplace)."""
    return {
        "schema": 1,
        "site": "dutypricing",
        "generated_at": "2026-12-01T08:00:00+00:00",
        "axes": {
            "country": [
                {"key": "ke", "name": "Kenya",
                 "attrs": {"code": "KE", "currency_code": "KES", "de_minimis_usd": 100}},
                {"key": "ng", "name": "Nigeria",
                 "attrs": {"code": "NG", "currency_code": "NGN", "de_minimis_usd": 0}},
            ],
            "category": [
                {"key": "clothing", "name": "Clothing"},
                {"key": "electronics", "name": "Electronics"},
            ],
            "provider": [
                {"key": "aliexpress", "name": "AliExpress",
                 "attrs": {"url": "https://aliexpress.com"}},
            ],
        },
        "facts": [
            {"scope": {"country": "ke", "category": "electronics"}, "label": "Electronics",
             "text": "0% import duty, 16% VAT, 0% excise, 4.5% levy",
             "source": "DutyPricing database (tax_rates)", "updated": "2026-12-01"},
            {"scope": {"country": "ke", "category": "clothing"}, "label": "Clothing",
             "text": "25% import duty, 16% VAT, 0% excise, 4.5% levy",
             "source": "DutyPricing database (tax_rates)", "updated": "2026-12-01"},
            {"scope": {"country": "ng", "category": "electronics"}, "label": "Electronics",
             "text": "20% import duty, 7.5% VAT, 0% excise, 0% levy",
             "source": "DutyPricing database (tax_rates)", "updated": "2026-12-01"},
        ],
        "posts": [
            {"slug": "kenya-phones", "title": "Phones in Kenya",
             "url": "https://dutypricing.com/en/blog/kenya-phones",
             "scope": {"country": "ke"}, "published_at": "2026-11-20T00:00:00+00:00"},
            {"slug": "kenya-laptops", "title": "Laptops in Kenya",
             "url": "https://dutypricing.com/en/blog/kenya-laptops",
             "scope": {"country": "ke"}, "published_at": "2026-11-10T00:00:00+00:00"},
            {"slug": "nigeria-phones", "title": "Phones in Nigeria",
             "url": "https://dutypricing.com/en/blog/nigeria-phones",
             "scope": {"country": "ng"}, "published_at": "2026-11-15T00:00:00+00:00"},
            {"slug": "aliexpress-duty", "title": "Does AliExpress charge duty?",
             "url": "https://dutypricing.com/en/blog/aliexpress-duty",
             "scope": {"provider": "aliexpress"}, "published_at": "2026-11-05T00:00:00+00:00"},
        ],
    }


def sample_data() -> SiteData:
    return parse_data(sample_raw(), "dutypricing")
