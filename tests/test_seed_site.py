"""Offline tests for `app/seed_site.py` — loading a site.json-shaped file (plus
a references folder) into the database.
"""

import json

import pytest

from app import seed_site, store
from app.sites import load_site


def _engine():
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    return engine


def _write_config(tmp_path, **overrides):
    config = {
        "id": "acme",
        "name": "Acme",
        "author": "Acme Team",
        "base_url": "https://acme.example/",
        "intro": "You write for Acme.",
        "topic_scope": "Only about anvils.",
        "cta": "the Acme tool",
        "image_fallbacks": ["anvil"],
        "links": {"post_path": "/blog/{slug}"},
        "api": {"url": "https://acme.example/api/posts"},
    }
    config.update(overrides)
    path = tmp_path / "site.json"
    path.write_text(json.dumps(config))
    return path


def test_seed_writes_a_loadable_site(tmp_path):
    engine = _engine()
    path = _write_config(tmp_path)
    slug = seed_site.seed(engine, path)
    assert slug == "acme"
    site = load_site(engine, "acme")
    assert site.name == "Acme"
    assert site.base_url == "https://acme.example"
    assert site.api_url == "https://acme.example/api/posts"
    assert site.image_fallbacks == ("anvil",)


def test_seed_is_idempotent_and_reflects_edits(tmp_path):
    """Re-running after editing the file updates the row, doesn't duplicate it."""
    engine = _engine()
    path = _write_config(tmp_path)
    seed_site.seed(engine, path)
    _write_config(tmp_path, name="Acme Renamed")
    seed_site.seed(engine, path)
    assert store.list_site_slugs(engine) == ["acme"]
    assert load_site(engine, "acme").name == "Acme Renamed"


def test_seed_reads_references_from_the_folder(tmp_path):
    engine = _engine()
    path = _write_config(tmp_path)
    refs_dir = tmp_path / "references"
    refs_dir.mkdir()
    (refs_dir / "voice.md").write_text("# Voice\n")
    (refs_dir / "sources.md").write_text("# Sources\n")
    # Not one of the six expected filenames — correctly ignored.
    (refs_dir / "notes.md").write_text("# Notes\n")

    seed_site.seed(engine, path, references_dir=refs_dir)
    site = load_site(engine, "acme")
    assert set(site.reference_paths) == {"voice", "sources"}
    assert site.reference_paths["voice"] == str(refs_dir / "voice.md")


def test_seed_with_no_references_dir_leaves_reference_paths_empty(tmp_path):
    engine = _engine()
    path = _write_config(tmp_path)
    seed_site.seed(engine, path)  # references_dir omitted
    assert load_site(engine, "acme").reference_paths == {}


def test_seed_sets_about_file_path(tmp_path):
    engine = _engine()
    path = _write_config(tmp_path)
    seed_site.seed(engine, path, about_file_path="/data/acme.json")
    assert load_site(engine, "acme").about_file_path == "/data/acme.json"


def test_seed_sets_api_token_and_omitting_it_preserves_the_token(tmp_path):
    engine = _engine()
    path = _write_config(tmp_path)
    seed_site.seed(engine, path, api_token=" s3cret ")
    assert load_site(engine, "acme").api_token == "s3cret"

    _write_config(tmp_path, name="Acme Renamed")
    seed_site.seed(engine, path)  # no api_token: must not wipe the stored one
    site = load_site(engine, "acme")
    assert site.name == "Acme Renamed"
    assert site.api_token == "s3cret"


def test_cli_main_sets_api_token(tmp_path, monkeypatch):
    db_url = f"sqlite:///{tmp_path / 'bot.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    path = _write_config(tmp_path)
    assert seed_site.main(["--config", str(path), "--api-token", "cli-token"]) == 0
    engine = store.make_engine(db_url)
    assert load_site(engine, "acme").api_token == "cli-token"


def test_seed_carries_vocab_through(tmp_path):
    engine = _engine()
    path = _write_config(tmp_path, vocab={"rate_noun": "fee schedule"})
    seed_site.seed(engine, path)
    assert load_site(engine, "acme").vocab.rate_noun == "fee schedule"


def test_find_references_only_matches_known_filenames(tmp_path):
    (tmp_path / "voice.md").write_text("x")
    (tmp_path / "random.md").write_text("x")
    found = seed_site.find_references(tmp_path)
    assert found == {"voice": str(tmp_path / "voice.md")}


def test_cli_main_reports_success(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'bot.db'}")
    path = _write_config(tmp_path)
    assert seed_site.main(["--config", str(path)]) == 0
    assert "Seeded site 'acme'" in capsys.readouterr().out


def test_cli_main_without_database_url_is_a_clear_error(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    path = _write_config(tmp_path)
    assert seed_site.main(["--config", str(path)]) == 1
    assert "db_url" in capsys.readouterr().out


def test_the_real_dutypricing_files_seed_cleanly():
    """The committed uploads/dutypricing/{site.json,references/} load without error."""
    from pathlib import Path

    engine = _engine()
    slug = seed_site.seed(
        engine, Path("uploads/dutypricing/site.json"),
        references_dir=Path("uploads/dutypricing/references"),
        about_file_path="uploads/dutypricing/data.json",
    )
    site = load_site(engine, slug)
    assert site.name == "DutyPricing"
    assert site.vocab.charge_names == ("duty", "VAT", "excise", "levy")
    assert set(site.reference_paths) == set(seed_site._REFERENCE_FILES)


def test_the_real_visaviewing_files_seed_cleanly():
    """The committed VisaViewing profile, references, and facts load without error."""
    from pathlib import Path

    from app.facts import load_data

    engine = _engine()
    slug = seed_site.seed(
        engine, Path("uploads/visaviewing/site.json"),
        references_dir=Path("uploads/visaviewing/references"),
        about_file_path="uploads/visaviewing/data.json",
    )
    site = load_site(engine, slug)
    assert site.name == "VisaViewing"
    assert [axis.key for axis in site.axes] == ["origin", "destination", "visa_type"]
    assert site.vocab.charge_names == ("visa fee", "processing time", "required documents")
    assert set(site.reference_paths) == set(seed_site._REFERENCE_FILES)
    data = load_data(site)
    assert data.find("origin", "NG").key == "nigeria"
    assert data.find("destination", "US").key == "usa"
    assert data.find("visa_type", "usa-b1b2").attrs["destination"] == "usa"
