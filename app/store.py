"""The bot's own database — not a target site's, the bot's.

Three tables, defined once here with plain SQLAlchemy Core (no ORM — this is
three small tables, an ORM is more machinery than the job needs):

- ``sites``           one row per site: identity, voice, link layout, API
                       endpoint (and its bearer token), and where its facts file
                       lives (``about_file_path``) — the same shape ``site.json``
                       used to hold as a file.
- ``site_references``  one row per (site, reference kind): where that
                       site's voice/sources/stories/... file lives.
- ``keywords``         every keyword the bot has ever used on a site —
                       the ledger `app/ledger.py` checks and writes to.

``sites`` and ``site_references`` are populated by an operator (today, by
hand or by a seed script; later, an admin panel) — the bot only ever reads
them. ``keywords`` is the bot's own: it reads AND writes that table, nothing
else does. The bot's database user has full rights on all three (there is no
reduced-permission mode to support), but in normal operation it only ever
exercises write access on ``keywords``.

Works against MySQL in production and SQLite in tests (`ensure_schema`'s
`create_all` and every query here use only portable SQLAlchemy Core — no
MySQL- or SQLite-specific SQL), so the test suite needs no real database
server.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Engine

metadata = sa.MetaData()

sites = sa.Table(
    "sites",
    metadata,
    sa.Column("slug", sa.String(100), primary_key=True),
    sa.Column("name", sa.String(255), nullable=False),
    sa.Column("author", sa.String(255), nullable=False),
    sa.Column("base_url", sa.String(500), nullable=False),
    sa.Column("intro", sa.Text, nullable=False),
    sa.Column("topic_scope", sa.Text, nullable=False),
    sa.Column("cta", sa.String(255)),
    sa.Column("image_fallbacks", sa.JSON),      # list[str]
    sa.Column("links", sa.JSON),                # {home_anchor, blog, post_path, pages}
    sa.Column("vocab", sa.JSON),                # see app.sites.Vocab
    sa.Column("axes", sa.JSON),                 # scope axes; null/empty = legacy profile
    sa.Column("api_url", sa.String(500)),
    sa.Column("api_token", sa.String(500), nullable=False, server_default=sa.text("''")),
    sa.Column("about_file_path", sa.String(1000)),   # path or URL to this site's facts file
)

site_references = sa.Table(
    "site_references",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column(
        "site_slug", sa.String(100),
        sa.ForeignKey("sites.slug", ondelete="CASCADE"), nullable=False,
    ),
    sa.Column("kind", sa.String(20), nullable=False),  # voice|stats|sources|stories|opinions|humour
    sa.Column("file_path", sa.String(1000), nullable=False),  # path or URL
    sa.UniqueConstraint("site_slug", "kind", name="uq_site_reference_kind"),
)

keywords = sa.Table(
    "keywords",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column(
        "site_slug", sa.String(100),
        sa.ForeignKey("sites.slug", ondelete="CASCADE"), nullable=False,
    ),
    sa.Column("keyword", sa.String(500), nullable=False),          # as submitted
    sa.Column("keyword_normalized", sa.String(500), nullable=False),  # casefold + collapsed whitespace
    sa.Column("kind", sa.String(20), nullable=False),               # primary|secondary
    sa.Column(
        "parent_keyword_id", sa.Integer,
        sa.ForeignKey("keywords.id", ondelete="CASCADE"),
    ),  # the primary keyword's row, for a secondary keyword; null for a primary row
    sa.Column("post_url", sa.String(1000)),
    sa.Column("published_at", sa.String(32)),  # ISO date, e.g. "2026-12-01"
    sa.UniqueConstraint("site_slug", "keyword_normalized", name="uq_site_keyword"),
)


def make_engine(db_url: str) -> Engine:
    """Create an engine for *db_url* (e.g. ``mysql+pymysql://user:pass@host/db``).

    SQLite (used by the test suite, never in production) doesn't enforce
    foreign keys or ``ON DELETE CASCADE`` by default — unlike MySQL/InnoDB,
    which always does — so it's turned on per-connection here. Without this,
    a test against SQLite could pass while the same behaviour would differ
    against the real database.
    """
    engine = sa.create_engine(db_url, future=True)
    if engine.dialect.name == "sqlite":
        sa.event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    return engine


def ensure_schema(engine: Engine) -> None:
    """Create missing tables and add newer columns to existing ones. Safe to call every run."""
    metadata.create_all(engine)
    columns = {col["name"] for col in sa.inspect(engine).get_columns("sites")}
    with engine.begin() as conn:
        if "api_token" not in columns:
            conn.execute(sa.text(
                "ALTER TABLE sites ADD COLUMN api_token VARCHAR(500) NOT NULL DEFAULT ''"
            ))
        if "axes" not in columns:
            conn.execute(sa.text("ALTER TABLE sites ADD COLUMN axes JSON"))


# ── Sites (read, + a small write API for seeding/admin use) ─────────────────


def get_site_row(engine: Engine, slug: str) -> dict | None:
    """The raw `sites` row for *slug*, as a plain dict, or None if there isn't one."""
    with engine.connect() as conn:
        row = conn.execute(sa.select(sites).where(sites.c.slug == slug)).mappings().first()
        return dict(row) if row else None


def list_site_slugs(engine: Engine) -> list[str]:
    """Every configured site's slug, sorted."""
    with engine.connect() as conn:
        return list(conn.execute(sa.select(sites.c.slug).order_by(sites.c.slug)).scalars())


def upsert_site(engine: Engine, slug: str, **fields: object) -> None:
    """Insert a new `sites` row, or update the existing one. For seeding/admin use."""
    with engine.begin() as conn:
        exists = conn.execute(sa.select(sites.c.slug).where(sites.c.slug == slug)).first()
        if exists:
            conn.execute(sa.update(sites).where(sites.c.slug == slug).values(**fields))
        else:
            conn.execute(sa.insert(sites).values(slug=slug, **fields))


def delete_site(engine: Engine, slug: str) -> None:
    """Remove a site and (via ON DELETE CASCADE) its references and keywords."""
    with engine.begin() as conn:
        conn.execute(sa.delete(sites).where(sites.c.slug == slug))


# ── Site references (read, + a small write API for seeding/admin use) ───────


def get_reference_paths(engine: Engine, slug: str) -> dict[str, str]:
    """``{kind: file_path}`` for every reference row *slug* has."""
    with engine.connect() as conn:
        rows = conn.execute(
            sa.select(site_references.c.kind, site_references.c.file_path)
            .where(site_references.c.site_slug == slug)
        ).all()
        return {kind: path for kind, path in rows}


def set_reference(engine: Engine, slug: str, kind: str, file_path: str) -> None:
    """Insert or update the `site_references` row for (*slug*, *kind*)."""
    with engine.begin() as conn:
        existing_id = conn.execute(
            sa.select(site_references.c.id).where(
                site_references.c.site_slug == slug, site_references.c.kind == kind
            )
        ).scalar()
        if existing_id is not None:
            conn.execute(
                sa.update(site_references)
                .where(site_references.c.id == existing_id)
                .values(file_path=file_path)
            )
        else:
            conn.execute(
                sa.insert(site_references).values(site_slug=slug, kind=kind, file_path=file_path)
            )

