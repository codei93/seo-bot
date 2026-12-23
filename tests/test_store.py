"""Offline tests for `app/store.py` itself — the schema and CRUD helpers that
`app/sites.py` and `app/ledger.py` build on. Those two modules exercise most of
this indirectly; this file covers what they don't.
"""

import sqlalchemy as sa

from app import store


def _engine():
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    return engine


def test_ensure_schema_is_idempotent():
    engine = _engine()
    store.ensure_schema(engine)  # second call must not error
    store.upsert_site(engine, "acme", name="Acme", author="A", base_url="https://acme.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    assert store.list_site_slugs(engine) == ["acme"]


def test_get_site_row_returns_none_for_unknown_slug():
    assert store.get_site_row(_engine(), "ghost") is None


def test_list_site_slugs_empty_when_no_sites():
    assert store.list_site_slugs(_engine()) == []


def test_upsert_site_round_trips_json_columns():
    engine = _engine()
    store.upsert_site(
        engine, "acme", name="Acme", author="A", base_url="https://acme.test",
        intro="i", topic_scope="t", cta="c",
        image_fallbacks=["a", "b"],
        links={"blog": {"path": "/blog", "anchor": "blog"}},
        vocab={"rate_noun": "fee schedule"},
        api_url="https://acme.test/api", api_token="tok-abc",
        about_file_path="/data/x.json", data_source="",
    )
    row = store.get_site_row(engine, "acme")
    assert row["api_token"] == "tok-abc"
    assert row["image_fallbacks"] == ["a", "b"]
    assert row["links"] == {"blog": {"path": "/blog", "anchor": "blog"}}
    assert row["vocab"] == {"rate_noun": "fee schedule"}


def test_upsert_site_updates_in_place_not_a_duplicate():
    engine = _engine()
    store.upsert_site(engine, "acme", name="Acme", author="A", base_url="https://acme.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    store.upsert_site(engine, "acme", name="Acme Renamed", author="A", base_url="https://acme.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    assert store.list_site_slugs(engine) == ["acme"]
    assert store.get_site_row(engine, "acme")["name"] == "Acme Renamed"


def test_ensure_schema_adds_api_token_to_an_existing_sites_table():
    """Pre-token databases gain the column on next use, with empty tokens."""
    engine = store.make_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE sites (
                slug VARCHAR(100) PRIMARY KEY,
                name VARCHAR(255) NOT NULL, author VARCHAR(255) NOT NULL,
                base_url VARCHAR(500) NOT NULL, intro TEXT NOT NULL,
                topic_scope TEXT NOT NULL, cta VARCHAR(255),
                image_fallbacks JSON, links JSON, vocab JSON,
                api_url VARCHAR(500), about_file_path VARCHAR(1000),
                data_source VARCHAR(100)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO sites (slug, name, author, base_url, intro, topic_scope)
            VALUES ('acme', 'Acme', 'A', 'https://acme.test', 'i', 't')
        """)

    store.ensure_schema(engine)

    columns = {c["name"] for c in sa.inspect(engine).get_columns("sites")}
    assert "api_token" in columns
    assert store.get_site_row(engine, "acme")["api_token"] == ""


def test_get_reference_paths_empty_when_none_set():
    engine = _engine()
    store.upsert_site(engine, "acme", name="Acme", author="A", base_url="https://acme.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    assert store.get_reference_paths(engine, "acme") == {}


def test_delete_site_cascades_to_both_references_and_keywords():
    engine = _engine()
    store.upsert_site(engine, "acme", name="Acme", author="A", base_url="https://acme.test",
                      intro="i", topic_scope="t", cta="c", image_fallbacks=[], links={}, vocab={},
                      api_url="", about_file_path="", data_source="")
    store.set_reference(engine, "acme", "voice", "/files/voice.md")
    with engine.begin() as conn:
        conn.execute(sa.insert(store.keywords).values(
            site_slug="acme", keyword="a", keyword_normalized="a", kind="primary",
            parent_keyword_id=None, post_url="u", published_at="2026-01-01",
        ))

    store.delete_site(engine, "acme")

    assert store.get_site_row(engine, "acme") is None
    assert store.get_reference_paths(engine, "acme") == {}
    with engine.connect() as conn:
        assert conn.execute(sa.select(store.keywords)).all() == []


def test_make_engine_enables_sqlite_foreign_keys():
    """Without this, ON DELETE CASCADE silently wouldn't fire on SQLite."""
    engine = store.make_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
