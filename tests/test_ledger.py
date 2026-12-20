"""Offline tests for the per-site keyword ledger (`app/ledger.py`), now backed
by the bot's own database (the `keywords` table in `app/store.py`) instead of
a CSV file.

Uses an in-memory SQLite engine per test. Pins the behaviour the design
depends on: a flat one-row-per-keyword table (linked by a real foreign key
rather than a packed list) so a primary and a secondary keyword share one
"used" namespace, live reads (no in-process cache to go stale — two targets in
the same invocation, or two separate processes, see each other's writes
immediately), a real unique constraint catching a race the old CSV never
could, and that nothing is ever recorded on anything but actual confirmed
success.
"""

import pytest
import sqlalchemy as sa

from app import store
from app.ledger import Conflict, LedgerEntry, LedgerError, load_ledger


def _engine():
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    store.upsert_site(engine, "acme", name="Acme", author="A", base_url="https://acme.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    store.upsert_site(engine, "other", name="Other", author="A", base_url="https://other.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    return engine


def test_empty_ledger_has_no_conflicts():
    ledger = load_ledger(_engine(), "acme")
    assert len(ledger) == 0
    assert ledger.conflicts("anything") == []


def test_record_then_conflict_on_the_same_keyword():
    ledger = load_ledger(_engine(), "acme")
    ledger.record("Kenya electronics duty", (), "https://x/1")
    conflicts = ledger.conflicts("kenya   electronics DUTY")  # case/whitespace differ
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c.requested_kind == "primary" and c.matched.kind == "primary"
    assert c.matched.post_url == "https://x/1"


def test_secondary_keyword_blocks_reuse_as_primary_or_secondary():
    ledger = load_ledger(_engine(), "acme")
    ledger.record("kenya electronics duty", ["electronics vat kenya", "kenya customs electronics"], "https://x/1")

    # The same phrase, now offered as a PRIMARY keyword for a new post.
    conflicts = ledger.conflicts("electronics vat kenya")
    assert len(conflicts) == 1
    assert conflicts[0].matched.kind == "secondary"
    assert conflicts[0].matched.primary_keyword == "kenya electronics duty"

    # And offered again as a secondary keyword of a different new post.
    conflicts = ledger.conflicts("some new primary", ["kenya customs electronics"])
    assert len(conflicts) == 1
    assert conflicts[0].requested_kind == "secondary"
    assert conflicts[0].matched.kind == "secondary"


def test_a_primary_keyword_blocks_reuse_as_a_secondary_keyword():
    """The two roles share one pool — a past primary can't resurface as a secondary."""
    ledger = load_ledger(_engine(), "acme")
    ledger.record("kenya electronics duty", (), "https://x/1")
    conflicts = ledger.conflicts("a new keyword", ["Kenya Electronics Duty"])
    assert len(conflicts) == 1
    assert conflicts[0].matched.kind == "primary"


def test_multiple_conflicts_are_all_reported():
    ledger = load_ledger(_engine(), "acme")
    ledger.record("a", ["b"], "https://x/1")
    ledger.record("c", ["d"], "https://x/2")
    conflicts = ledger.conflicts("a", ["c", "d", "new one"])
    assert {c.requested for c in conflicts} == {"a", "c", "d"}


def test_no_conflict_for_entirely_new_keywords():
    ledger = load_ledger(_engine(), "acme")
    ledger.record("a", ["b"], "https://x/1")
    assert ledger.conflicts("totally new", ["also new"]) == []


def test_repeating_a_phrase_within_the_same_request_is_not_a_self_conflict():
    """Primary == secondary in the SAME request isn't 'reuse' — only history is."""
    ledger = load_ledger(_engine(), "acme")
    assert ledger.conflicts("same phrase", ["same phrase", "same phrase"]) == []


def test_record_updates_are_immediately_visible_no_cache_to_go_stale():
    """Two targets in one run: the second must see the first's just-recorded keywords."""
    ledger = load_ledger(_engine(), "acme")
    assert ledger.conflicts("kenya electronics duty") == []
    ledger.record("kenya electronics duty", ["electronics vat kenya"], "https://x/1")
    assert len(ledger.conflicts("electronics vat kenya")) == 1


def test_a_second_ledger_instance_sees_the_firsts_writes_too():
    """Unlike the old CSV cache, there is nothing process-local to go stale —
    even a brand-new KeywordLedger over the same engine sees it immediately."""
    engine = _engine()
    load_ledger(engine, "acme").record("kenya electronics duty", ["electronics vat kenya"], "https://x/1")
    fresh = load_ledger(engine, "acme")
    assert len(fresh) == 2
    assert len(fresh.conflicts("kenya electronics duty")) == 1
    assert len(fresh.conflicts("electronics vat kenya")) == 1


def test_record_empty_and_duplicate_secondary_keywords_are_skipped():
    engine = _engine()
    ledger = load_ledger(engine, "acme")
    ledger.record("primary", ["", "  ", "dup", "DUP", "primary"], "https://x/1")
    with engine.connect() as conn:
        rows = conn.execute(sa.select(store.keywords).where(store.keywords.c.site_slug == "acme")).mappings().all()
    # primary + exactly one "dup" row (blank/duplicate/self-repeat dropped).
    assert len(rows) == 2
    assert any(r["keyword"] == "dup" and r["kind"] == "secondary" for r in rows)


def test_conflict_message_names_role_and_post():
    entry = LedgerEntry("vat kenya", "secondary", "kenya electronics duty", "https://x/1", "2026-12-01")
    c = Conflict(requested="VAT Kenya", requested_kind="primary", matched=entry)
    msg = str(c)
    assert "'VAT Kenya'" in msg
    assert "secondary keyword of 'kenya electronics duty'" in msg
    assert "2026-12-01" in msg and "https://x/1" in msg


# ── Cross-site isolation ───────────────────────────────────────────────────────


def test_keywords_are_isolated_per_site():
    engine = _engine()
    load_ledger(engine, "acme").record("kenya electronics duty", (), "https://x/1")
    other = load_ledger(engine, "other")
    assert other.conflicts("kenya electronics duty") == []
    assert len(other) == 0
    assert len(load_ledger(engine, "acme")) == 1


# ── Database-level guarantees a flat file could never give ────────────────────


def test_unique_constraint_prevents_a_true_duplicate_write():
    """A race past the conflicts() check is caught by the database itself.

    This bypasses KeywordLedger.record() (which would catch and re-raise as
    LedgerError) to show the guarantee lives in the schema, not the wrapper —
    even a bug in this module's own code couldn't silently double-write a
    keyword, which a flat CSV never guaranteed at all.
    """
    engine = _engine()
    ledger = load_ledger(engine, "acme")
    ledger.record("kenya electronics duty", (), "https://x/1")
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(sa.insert(store.keywords).values(
                site_slug="acme", keyword="Kenya Electronics Duty",
                keyword_normalized="kenya electronics duty", kind="primary",
                parent_keyword_id=None, post_url="https://x/2", published_at="2026-12-02",
            ))


def test_deleting_a_site_cascades_to_its_keywords():
    engine = _engine()
    load_ledger(engine, "acme").record("kenya electronics duty", (), "https://x/1")
    store.delete_site(engine, "acme")
    with engine.connect() as conn:
        rows = conn.execute(sa.select(store.keywords)).all()
    assert rows == []


def test_unknown_site_slug_is_rejected_by_the_foreign_key():
    ledger = load_ledger(_engine(), "ghost")
    with pytest.raises(LedgerError):
        ledger.record("x", (), "https://x/1")


# ── record() is all-or-nothing ──────────────────────────────────────────────


def test_record_is_one_transaction():
    """If recording a keyword fails partway, it leaves nothing behind."""
    engine = _engine()
    ledger = load_ledger(engine, "ghost-site")  # no such site -> FK violation
    with pytest.raises(LedgerError):
        ledger.record("a", ["b", "c"], "https://x/1")
    with engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(store.keywords)).scalar_one() == 0
