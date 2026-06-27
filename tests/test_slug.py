"""Offline tests for slug generation, read-time, category resolution, and the
draft row builder — all the pure logic in `publish.py`, no DB/network.
"""

from app.models import Category, Country, Draft
from app.publish import _read_time, _resolve_category, build_row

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


def test_slug_is_url_safe_and_lowercased():
    """Title punctuation/case collapses to a clean kebab slug."""
    row = build_row(_DRAFT, _COUNTRY, _CATEGORIES[0], None, "DutyBridge")
    assert row["slug"] == "how-to-calculate-import-duty-on-electronics-in-kenya"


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


def test_build_row_defaults_to_draft():
    """Without publish=True the row must be an unpublished draft."""
    row = build_row(_DRAFT, _COUNTRY, _CATEGORIES[0], "https://img", "DutyBridge")
    assert row["is_published"] is False
    assert row["published_at"] is None
    assert row["country_id"] == "c-uuid"
    assert row["category_id"] == "cat-elec"
    assert row["cover_image_url"] == "https://img"
    # id / updated_at are left to Postgres defaults.
    assert "id" not in row and "updated_at" not in row


def test_build_row_publish_flag():
    """With publish=True the row must be live with a timestamp."""
    row = build_row(_DRAFT, _COUNTRY, _CATEGORIES[0], "https://img", "DutyBridge", publish=True)
    assert row["is_published"] is True
    assert row["published_at"] is not None
    assert row["country_id"] == "c-uuid"
    assert row["category_id"] == "cat-elec"
    assert row["cover_image_url"] == "https://img"
    assert "id" not in row and "updated_at" not in row
