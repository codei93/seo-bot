"""Shared test fixtures: a DutyPricing-shaped `Site`, a small `SiteData`, and a
seeded in-memory database for end-to-end tests.

Kept out of `conftest.py` so tests can import them by name (`from helpers
import make_site`). Nothing here touches a real database or the network —
`seeded_engine` uses SQLite in memory (see `app/store.py` for why that's a
faithful stand-in for the MySQL used in production).
"""

from pathlib import Path

from app import store
from app.facts import SiteData, parse_data
from app.sites import PageLink, Site, Vocab

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# The six reference kinds every site can have a file for (app/store.py's
# site_references.kind column; app/generation/references.py's Refs reads them).
REFERENCE_KINDS = ("voice", "stats", "sources", "stories", "opinions", "humour")


def fixture_ref_locations(dir_path: Path = FIXTURES / "references") -> dict[str, str]:
    """``{kind: path}`` for the fixture `.md` files, as `Refs`/`Site.reference_paths` expect."""
    return {kind: str(dir_path / f"{kind}.md") for kind in REFERENCE_KINDS}


def make_site(**overrides) -> Site:
    """A DutyPricing-shaped `Site`, with no database involved.

    Its reference files resolve to `tests/fixtures/references/*.md` and its
    facts file to nothing (`about_file_path=""`) unless overridden — pass
    `about_file_path=str(some_tmp_file)` for a test that needs `load_data` to
    actually read something.
    """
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
        api_token="tok-123",
        data_source="",
        vocab=Vocab(),
        about_file_path="",
        reference_paths=fixture_ref_locations(),
    )
    fields.update(overrides)
    return Site(**fields)


def sample_raw() -> dict:
    """A small valid facts file (Kenya + Nigeria, two categories, one marketplace)."""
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


# ── Database fixtures ─────────────────────────────────────────────────────────


def seeded_engine(*, about_file_path: str = "", references: bool = True):
    """An in-memory SQLite engine with the schema created and one site seeded.

    The seeded row matches `make_site()`'s defaults (so a test can freely
    compare `load_site(engine, "dutypricing")` against `make_site()`), plus,
    unless `references=False`, one `site_references` row per fixture `.md`
    file. Pass `about_file_path` to also give the site a facts file to load.
    """
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    site = make_site(about_file_path=about_file_path)
    store.upsert_site(
        engine, site.id,
        name=site.name, author=site.author, base_url=site.base_url,
        intro=site.intro, topic_scope=site.topic_scope, cta=site.cta,
        image_fallbacks=list(site.image_fallbacks),
        links={
            "home_anchor": site.home_anchor,
            "blog": {"path": site.blog_path, "anchor": site.blog_anchor},
            "post_path": site.post_path,
            "pages": {
                axis: {"path": p.path, "anchor": p.anchor} for axis, p in site.pages.items()
            },
        },
        vocab={},  # defaults match Vocab()'s own defaults — nothing to override
        api_url=site.api_url,
        api_token=site.api_token,
        about_file_path=about_file_path,
        data_source=site.data_source,
    )
    if references:
        for kind, path in fixture_ref_locations().items():
            store.set_reference(engine, site.id, kind, path)
    return engine
