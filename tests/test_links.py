"""Offline tests for internal/external link building and validation.

The `blog_posts` query is mocked; the external allow-list points at the fixture
`sources.md`.
"""

from pathlib import Path

from app.generation import links as links_mod
from app.generation.references import Refs
from app.models import Country

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "references"
_KE = Country(id="ke-uuid", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)


class _FakeQuery:
    """Minimal chainable stand-in for the supabase query builder."""

    def __init__(self, rows):
        self._rows = rows

    def select(self, *a, **k):
        return self

    def eq(self, *a, **k):
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def execute(self):
        class _R:
            data = self._rows
        return _R()


class _FakeDB:
    def __init__(self, rows):
        self._rows = rows

    def table(self, name):
        return _FakeQuery(self._rows)


def test_internal_links_always_yield_at_least_three():
    """Even with no related posts, home + blog index + country are present."""
    db = _FakeDB([])
    out = links_mod.build_internal_links(db, _KE)
    urls = [l.url for l in out]
    assert "https://dutypricing.com/en" in urls
    assert "https://dutypricing.com/en/blog" in urls
    assert "https://dutypricing.com/en/ke" in urls
    assert len(out) >= 3


def test_internal_links_include_related_and_exclude_current():
    rows = [
        {"slug": "kenya-phones", "title": "Phones in Kenya"},
        {"slug": "current", "title": "Current post"},
        {"slug": "kenya-laptops", "title": "Laptops in Kenya"},
    ]
    out = links_mod.build_internal_links(_FakeDB(rows), _KE, current_slug="current")
    urls = [l.url for l in out]
    assert "https://dutypricing.com/en/blog/kenya-phones" in urls
    assert "https://dutypricing.com/en/blog/kenya-laptops" in urls
    assert "https://dutypricing.com/en/blog/current" not in urls


def test_internal_links_degrade_on_db_none():
    """No DB handle → just the static three, no crash."""
    out = links_mod.build_internal_links(None, _KE)
    assert len(out) == 3


def test_build_links_combines_internal_and_external():
    refs = Refs(_FIXTURES)
    ctx = links_mod.build_links(_FakeDB([]), _KE, "Electronics", refs=refs)
    assert len(ctx.internal) >= 3
    assert len(ctx.external) >= 1
    assert any("kra.go.ke" in l.url for l in ctx.external)
    # allowed_urls is the union, used by the validator.
    assert "https://dutypricing.com/en" in ctx.allowed_urls()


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
    n_int, n_ext = links_mod.count_links(content, allowed)
    assert n_int == 1
    assert n_ext == 1
