"""Offline tests for the per-site keyword ledger (`app/ledger.py`).

Pins the behaviour the design depends on: a flat one-row-per-keyword table so
a primary and a secondary keyword share one "used" namespace, in-run updates
(two targets in the same invocation conflict with each other), and that
nothing is ever recorded on anything but actual confirmed success.
"""

import pytest

from app.ledger import Conflict, LedgerError, LedgerEntry, load_ledger


def test_missing_file_starts_empty(tmp_path):
    ledger = load_ledger(tmp_path / "keywords.csv")
    assert len(ledger) == 0
    assert ledger.conflicts("anything") == []


def test_record_then_conflict_on_the_same_keyword(tmp_path):
    ledger = load_ledger(tmp_path / "keywords.csv")
    ledger.record("Kenya electronics duty", (), "https://x/1")
    conflicts = ledger.conflicts("kenya   electronics DUTY")  # case/whitespace differ
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c.requested_kind == "primary" and c.matched.kind == "primary"
    assert c.matched.post_url == "https://x/1"


def test_secondary_keyword_blocks_reuse_as_primary_or_secondary(tmp_path):
    ledger = load_ledger(tmp_path / "keywords.csv")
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


def test_a_primary_keyword_blocks_reuse_as_a_secondary_keyword(tmp_path):
    """The two roles share one pool — a past primary can't resurface as a secondary."""
    ledger = load_ledger(tmp_path / "keywords.csv")
    ledger.record("kenya electronics duty", (), "https://x/1")
    conflicts = ledger.conflicts("a new keyword", ["Kenya Electronics Duty"])
    assert len(conflicts) == 1
    assert conflicts[0].matched.kind == "primary"


def test_multiple_conflicts_are_all_reported(tmp_path):
    ledger = load_ledger(tmp_path / "keywords.csv")
    ledger.record("a", ["b"], "https://x/1")
    ledger.record("c", ["d"], "https://x/2")
    conflicts = ledger.conflicts("a", ["c", "d", "new one"])
    assert {c.requested for c in conflicts} == {"a", "c", "d"}


def test_no_conflict_for_entirely_new_keywords(tmp_path):
    ledger = load_ledger(tmp_path / "keywords.csv")
    ledger.record("a", ["b"], "https://x/1")
    assert ledger.conflicts("totally new", ["also new"]) == []


def test_repeating_a_phrase_within_the_same_request_is_not_a_self_conflict(tmp_path):
    """Primary == secondary in the SAME request isn't 'reuse' — only history is."""
    ledger = load_ledger(tmp_path / "keywords.csv")
    assert ledger.conflicts("same phrase", ["same phrase", "same phrase"]) == []


def test_record_updates_the_in_memory_ledger_immediately(tmp_path):
    """Two targets in one run: the second must see the first's just-recorded keywords."""
    ledger = load_ledger(tmp_path / "keywords.csv")
    assert ledger.conflicts("kenya electronics duty") == []
    ledger.record("kenya electronics duty", ["electronics vat kenya"], "https://x/1")
    assert len(ledger.conflicts("electronics vat kenya")) == 1


def test_record_empty_and_duplicate_secondary_keywords_are_skipped(tmp_path):
    path = tmp_path / "keywords.csv"
    ledger = load_ledger(path)
    ledger.record("primary", ["", "  ", "dup", "DUP", "primary"], "https://x/1")
    rows = path.read_text().splitlines()
    # header + primary + exactly one "dup" row (blank/duplicate/self-repeat dropped).
    assert len(rows) == 3
    assert any("dup,secondary" in r for r in rows)


def test_conflict_message_names_role_and_post():
    entry = LedgerEntry("vat kenya", "secondary", "kenya electronics duty", "https://x/1", "2026-12-01")
    c = Conflict(requested="VAT Kenya", requested_kind="primary", matched=entry)
    msg = str(c)
    assert "'VAT Kenya'" in msg
    assert "secondary keyword of 'kenya electronics duty'" in msg
    assert "2026-12-01" in msg and "https://x/1" in msg


# ── Persistence across loads ──────────────────────────────────────────────────


def test_entries_persist_across_separate_load_calls(tmp_path):
    path = tmp_path / "keywords.csv"
    load_ledger(path).record("kenya electronics duty", ["electronics vat kenya"], "https://x/1")

    reloaded = load_ledger(path)
    assert len(reloaded) == 2
    assert len(reloaded.conflicts("kenya electronics duty")) == 1
    assert len(reloaded.conflicts("electronics vat kenya")) == 1


def test_appending_in_a_second_run_does_not_lose_the_first_runs_rows(tmp_path):
    path = tmp_path / "keywords.csv"
    load_ledger(path).record("a", (), "https://x/1")
    second = load_ledger(path)
    second.record("b", (), "https://x/2")
    assert len(load_ledger(path)) == 2


def test_file_format_is_a_flat_one_row_per_keyword_table(tmp_path):
    """The 'better way': no packed secondary-keyword list inside one cell."""
    path = tmp_path / "keywords.csv"
    load_ledger(path).record("primary kw", ["sec one", "sec two"], "https://x/1")
    lines = path.read_text().splitlines()
    assert lines[0] == "keyword,kind,primary_keyword,post_url,published_at"
    assert len(lines) == 4  # header + 1 primary + 2 secondary, never a packed cell
    assert "sec one,secondary,primary kw" in lines[2]


# ── Malformed file ───────────────────────────────────────────────────────────


def test_missing_column_is_a_clear_error(tmp_path):
    path = tmp_path / "keywords.csv"
    path.write_text("keyword,kind,primary_keyword,post_url\na,primary,,https://x\n")
    with pytest.raises(LedgerError, match="missing column"):
        load_ledger(path)


def test_invalid_kind_is_a_clear_error(tmp_path):
    path = tmp_path / "keywords.csv"
    path.write_text("keyword,kind,primary_keyword,post_url,published_at\na,sideways,,https://x,2026-01-01\n")
    with pytest.raises(LedgerError, match="invalid kind"):
        load_ledger(path)


def test_empty_keyword_cell_is_a_clear_error(tmp_path):
    path = tmp_path / "keywords.csv"
    path.write_text("keyword,kind,primary_keyword,post_url,published_at\n,primary,,https://x,2026-01-01\n")
    with pytest.raises(LedgerError, match="empty keyword"):
        load_ledger(path)
