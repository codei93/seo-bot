"""Offline tests for build_row: TL;DR folding + faqs always written.

The base slug/read-time/category tests live in test_slug.py; these cover the
fields added by the brief-pipeline upgrade.
"""

from app.models import Category, Country, Draft
from app.publish import _compose_body, build_row

_COUNTRY = Country(id="c-uuid", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)
_CAT = Category(id="cat-elec", name="Electronics", slug="electronics")
_FAQS = ({"question": "Q1?", "answer": "A1."}, {"question": "Q2?", "answer": "A2."})
_DRAFT = Draft(
    title="Import Duty on Electronics in Kenya",
    meta_description="A guide.",
    content="## Intro\n\nBody paragraph one.",
    category="Electronics",
    image_query="kenya electronics",
    tldr="Electronics imports attract duty plus VAT.",
    keyword_cluster=("a", "b", "c", "d"),
    faqs=_FAQS,
)


def test_compose_body_prepends_tldr_blockquote():
    body = _compose_body(_DRAFT)
    # Keyword (title) was injected because tldr didn't contain it
    assert body.startswith(
        "> **Quick answer:** Import Duty on Electronics in Kenya — electronics "
        "imports attract duty plus VAT."
    )
    assert "Body paragraph one." in body


def test_compose_body_injects_keyword_when_missing():
    """When the tldr omits the keyword, it is prepended to the first sentence."""
    body = _compose_body(_DRAFT)
    assert "> **Quick answer:** Import Duty on Electronics in Kenya — electronics" in body


def test_compose_body_skips_injection_when_keyword_present():
    """When the tldr already contains the keyword, it is not doubled."""
    draft = Draft(
        title="Electronics Duty Kenya",
        meta_description="m", content="## Intro\n\nBody.",
        category="Electronics", image_query="q",
        tldr="Electronics Duty Kenya — here is the full guide.",
    )
    body = _compose_body(draft)
    assert body.startswith("> **Quick answer:** Electronics Duty Kenya —")


def test_compose_body_no_double_tldr():
    """If the body already opens with a TL;DR, it isn't added twice."""
    draft = Draft(
        title="t", meta_description="m", content="> **Quick answer:** already here\n\nBody.",
        category="Electronics", image_query="q", tldr="something",
    )
    body = _compose_body(draft)
    assert body.count("**Quick answer:**") == 1


def test_compose_body_skips_when_no_tldr():
    draft = Draft(
        title="t", meta_description="m", content="Just a body.",
        category="Electronics", image_query="q",
    )
    assert _compose_body(draft) == "Just a body."


def test_build_row_writes_faqs():
    row = build_row(_DRAFT, _COUNTRY, _CAT, None, "DutyBridge")
    assert row["faqs"] == [
        {"question": "Q1?", "answer": "A1."},
        {"question": "Q2?", "answer": "A2."},
    ]


def test_build_row_faqs_null_when_empty():
    """Empty faqs tuple → column set to None (not an empty list)."""
    draft = Draft(
        title="t", meta_description="m", content="Body.",
        category="Electronics", image_query="q", faqs=(),
    )
    row = build_row(draft, _COUNTRY, _CAT, None, "DutyBridge")
    assert row["faqs"] is None
