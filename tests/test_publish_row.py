"""Offline tests for the API payload: TL;DR folding + faqs always sent.

The base slug/read-time/category tests live in test_slug.py; these cover the
fields added by the brief-pipeline upgrade.
"""

from app.models import Category, Country, Draft
from app.publish import _compose_body, build_payload
from helpers import make_site

_SITE = make_site()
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


def _payload(draft):
    return build_payload(
        draft, _SITE, country=_COUNTRY, category=_CAT, provider=None,
        cover_url=None, keyword="kw",
    )


def test_payload_sends_faqs():
    assert _payload(_DRAFT)["faqs"] == [
        {"question": "Q1?", "answer": "A1."},
        {"question": "Q2?", "answer": "A2."},
    ]


def test_payload_faqs_empty_list_when_none():
    """No faqs → an empty list (never null), so the endpoint can always iterate."""
    draft = Draft(
        title="t", meta_description="m", content="Body.",
        category="Electronics", image_query="q", faqs=(),
    )
    assert _payload(draft)["faqs"] == []


def test_payload_carries_both_the_folded_body_and_the_separate_tldr():
    """Sites that don't render the blockquote can still use the raw tldr."""
    payload = _payload(_DRAFT)
    assert payload["content"].startswith("> **Quick answer:**")
    assert payload["tldr"] == "Electronics imports attract duty plus VAT."
