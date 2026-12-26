"""Offline tests for slug generation, read-time, category resolution, and the
API payload builder — all the pure logic in `publish.py`, no DB/network.
"""

from app.models import Category, Country, Draft
from app.publish import _read_time, _resolve_category, build_payload
from helpers import make_site

_SITE = make_site()
_COUNTRY = Country(
    id="c-uuid", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0
)
_CATEGORIES = [
    Category(id="cat-elec", name="Electronics", slug="electronics"),
    Category(id="cat-cloth", name="Clothing", slug="clothing"),
]
_DRAFT = Draft(
    title="How to Calculate Import Duty on Electronics in Kenya!",
    meta_description="A guide.",
    content="word " * 400,  # 400 words -> ~2 min
    category="Electronics",
    image_query="kenya electronics",
)


def _payload(category, cover_url=None):
    return build_payload(
        _DRAFT, _SITE, country=_COUNTRY, category=category, provider=None,
        cover_url=cover_url, keyword="kw",
    )


def test_slug_is_url_safe_and_lowercased():
    """Title punctuation/case collapses to a clean kebab slug."""
    payload = _payload(_CATEGORIES[0])
    assert payload["slug"] == "how-to-calculate-import-duty-on-electronics-in-kenya"


def test_read_time_rounds_from_word_count():
    """400 words at 200 wpm ≈ 2 minutes; empty body floors at 1."""
    assert _read_time("word " * 400) == 2
    assert _read_time("") == 1


def test_resolve_category_matches_name_case_insensitively():
    """The model's free-text category maps back to a real category row."""
    assert _resolve_category("electronics", _CATEGORIES).id == "cat-elec"
    assert _resolve_category("CLOTHING", _CATEGORIES).id == "cat-cloth"


def test_resolve_category_returns_none_for_unknown():
    """An off-niche category yields None so publish can reject the draft."""
    assert _resolve_category("Jewelry", _CATEGORIES) is None


def test_payload_omits_publish_flag_by_default():
    """Default runs stay drafts: nothing in the payload asks for live."""
    payload = _payload(_CATEGORIES[0], "https://img")
    for key in ("is_published", "published_at", "publish", "status"):
        assert key not in payload
    assert payload["cover_image_url"] == "https://img"
    assert payload["author"] == "DutyBridge"
    # Database ids are the site's business; the bot sends keys only.
    assert "id" not in payload and "country_id" not in payload


def test_payload_can_explicitly_request_immediate_publication():
    payload = build_payload(
        _DRAFT, _SITE, country=_COUNTRY, category=_CATEGORIES[0], provider=None,
        cover_url=None, keyword="kw", published=True,
    )
    assert payload["is_published"] is True
    assert "published_at" not in payload  # timestamp is always server-generated


def test_payload_scope_uses_entity_keys():
    assert _payload(_CATEGORIES[0])["scope"] == {"country": "c-uuid", "category": "cat-elec"}


def test_payload_carries_the_keyword_for_the_site_to_record():
    payload = build_payload(
        _DRAFT, _SITE, country=_COUNTRY, category=_CATEGORIES[0], provider=None,
        cover_url=None, keyword="kenya electronics duty",
        secondary_keywords=("a", "b"),
    )
    assert payload["keyword"] == "kenya electronics duty"
    assert payload["secondary_keywords"] == ["a", "b"]
