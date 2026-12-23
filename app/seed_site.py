"""Load a site's config from a JSON file + a references folder and write it
into the ``sites``/``site_references`` tables.

    python -m app.seed_site --config uploads/dutypricing/site.json \\
        --references-dir uploads/dutypricing/references \\
        --about-file-path uploads/dutypricing/data.json

The JSON file is the same shape the bot read directly before it moved to a
database (``id``, ``name``, ``intro``, ``links``, ``vocab``, ``api.url``, ...);
``uploads/dutypricing/site.json`` and its ``references/*.md`` files are kept in
this repo as exactly that — a version-controlled, reviewable source for
DutyPricing's own config, re-seeded with this script rather than read directly
at runtime. Re-running it for the same site updates the existing rows (an
upsert), so it doubles as "reapply this site's config" after an edit.

Useful for: the one-time file -> database migration, local development without
an admin panel, and keeping a diffable backup of a site's config that can be
reapplied at any time — the actual admin panel can seed rows its own way and
never needs this script at all.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from config import Config
from . import store

# kind -> expected filename directly inside --references-dir.
_REFERENCE_FILES = {
    "voice": "voice.md",
    "stats": "stats.md",
    "sources": "sources.md",
    "stories": "stories.md",
    "opinions": "opinions.md",
    "humour": "humour.md",
}


def load_config(path: Path) -> dict:
    """Read a ``site.json``-shaped file and flatten it to `sites` table columns."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    api = raw.get("api") if isinstance(raw.get("api"), dict) else {}
    return {
        "slug": raw["id"],
        "name": raw.get("name", ""),
        "author": raw.get("author") or raw.get("name", ""),
        "base_url": raw.get("base_url", ""),
        "intro": raw.get("intro", ""),
        "topic_scope": raw.get("topic_scope", ""),
        "cta": raw.get("cta") or raw.get("name", ""),
        "image_fallbacks": raw.get("image_fallbacks") or [],
        "links": raw.get("links") or {},
        "vocab": raw.get("vocab") or {},
        "api_url": api.get("url", ""),
        "data_source": raw.get("data_source", ""),
    }


def find_references(dir_path: Path) -> dict[str, str]:
    """``{kind: path}`` for every expected reference file that exists in *dir_path*."""
    found = {}
    for kind, filename in _REFERENCE_FILES.items():
        path = dir_path / filename
        if path.is_file():
            found[kind] = str(path)
    return found


def seed(
    engine,
    config_path: Path,
    *,
    references_dir: Path | None = None,
    about_file_path: str = "",
    api_token: str | None = None,
) -> str:
    """Upsert one site's rows from file-based config. Returns its slug.

    *api_token* is deliberately not read from ``site.json`` (secrets do not
    belong in a committed file). Pass it here or set ``sites.api_token``
    directly; omitting it leaves an existing token untouched.
    """
    fields = load_config(config_path)
    slug = fields.pop("slug")
    extra = {} if api_token is None else {"api_token": api_token.strip()}
    store.upsert_site(engine, slug, about_file_path=about_file_path, **fields, **extra)
    if references_dir is not None:
        for kind, path in find_references(references_dir).items():
            store.set_reference(engine, slug, kind, path)
    return slug


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, type=Path, help="Path to a site.json-shaped file.")
    parser.add_argument(
        "--references-dir", type=Path, default=None,
        help="Folder containing voice.md, stats.md, sources.md, stories.md, opinions.md, humour.md.",
    )
    parser.add_argument(
        "--about-file-path", default="",
        help="Path or URL to this site's facts file (sets about_file_path).",
    )
    parser.add_argument(
        "--api-token", default=None,
        help="Bearer token for this site's API (sets sites.api_token; omit to keep the existing value).",
    )
    args = parser.parse_args(argv)

    cfg = Config.load()
    try:
        cfg.require("db_url")
    except RuntimeError as err:
        print(f"Error: {err}")
        return 1

    engine = store.make_engine(cfg.db_url)
    store.ensure_schema(engine)
    slug = seed(
        engine, args.config,
        references_dir=args.references_dir,
        about_file_path=args.about_file_path,
        api_token=args.api_token,
    )
    print(f"Seeded site {slug!r}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
