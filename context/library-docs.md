# Library Docs

Project-specific usage for every third-party library and service in seo-bot.
Read the relevant section before implementing a feature that touches it.

## Before Using Any Library

1. Read `AGENTS.md` and `context/code-standards.md`.
2. Check `requirements.txt` before adding or upgrading anything.
3. Follow the project-specific patterns below instead of generic examples.

Authority order: `AGENTS.md` (constraints) → `code-standards.md` (project
conventions) → this file (library-specific patterns).

---

## SQLAlchemy 2.x (`sqlalchemy>=2.0,<3`)

**Where:** `app/store.py`, `app/ledger.py`, `app/sites.py`.

**Patterns:**

- Use SQLAlchemy **Core**, not the ORM. Tables are declared once on the shared
  `metadata` in `app/store.py`.
- Create engines through `store.make_engine(db_url)` and initialize with
  `store.ensure_schema(engine)`; it creates missing tables and upgrades existing
  ones (e.g. adds `sites.api_token`).
- Use `with engine.begin() as conn:` for writes and `sa.select(...)` for reads.
- Keep queries portable between MySQL and SQLite. Do not rely on backend-only
  SQL except the idempotent upgrade guarded inside `ensure_schema()`.
- `make_engine()` enables `PRAGMA foreign_keys=ON` on SQLite connections so
  cascade behavior matches MySQL in tests.

---

## PyMySQL (`pymysql>=1.1,<2`)

**Where:** production `DATABASE_URL` driver
(`mysql+pymysql://user:password@host/seo_bot`).

**Patterns:**

- Never import or call PyMySQL directly; SQLAlchemy owns the connection.
- Tests never require PyMySQL because they use in-memory SQLite.
- Keep database credentials only in `.env`/environment; never commit them.

---

## requests (`requests>=2.31,<3`)

**Where:** `app/remote_file.py`, `app/clients/llm.py`,
`app/clients/unsplash.py`, `app/publish.py`.

**Patterns:**

- Always set an explicit timeout.
- Catch `requests.RequestException` at the boundary and translate it to the
  module's own error (`FetchError`, `LLMError`, or `PublishResult`), chaining the
  original error.
- Use `raise_for_status()` for non-retryable paths.
- Retry only transient failures (network errors, 429, 5xx) with bounded backoff;
  honour `Retry-After` where the existing modules do. Never retry permanent 4xx
  auth/validation failures.
- Do not add ad-hoc provider or publish requests in business logic; use
  `app/clients/llm.py` and `app/publish.py`.

---

## python-dotenv (`python-dotenv>=1.0,<2`)

**Where:** `config.py` only.

**Patterns:**

- `config.py` calls `load_dotenv(Path(__file__).resolve().parent / ".env",
  override=False)` once; real shell environment variables win.
- Read settings through `Config.load()` and validate with `Config.require()`.
- Add new keys to `.env.example` with a comment; never commit real `.env`
  values.
- Per-site secrets (API tokens) belong on the site database row, not in `.env`.

---

## python-slugify (`python-slugify>=8.0,<9`)

**Where:** `app/publish.py`.

**Patterns:**

- Use `slugify(draft.title)` to produce the URL-safe draft slug.
- Duplicate slugs are handled by the target endpoint returning `409`; report
  that as `skipped-duplicate`, not as a retryable failure.

---

## pytest (`pytest>=8.0,<9`)

**Where:** `tests/`.

**Patterns:**

- `tests/conftest.py` adds the repo root to `sys.path`; no package install is
  needed.
- Use `tests/helpers.py` for `make_site`, sample facts data, fixture reference
  paths, and `seeded_engine` (in-memory SQLite).
- Mock all external calls with `monkeypatch`; tests must stay offline.
- Run from the repo root:

```bash
.venv/bin/python -m pytest -q
```

---

## LLM providers and OpenClaw gateway

**Where:** configuration in `config.py`; HTTP and retry logic in
`app/clients/llm.py`; prompt assembly in `app/generation/prompts.py`.

**Provider model:**

- All supported backends speak the OpenAI chat-completions protocol. Add
  providers through `LLM_PROVIDERS` plus `LLM_<NAME>_*` env vars, not by writing
  a new client.
- `ProviderConfig.kind` is `"openai"` for plain completions or `"openclaw"` for
  the OpenClaw agent gateway (pins the model via `x-openclaw-model` and runs
  agent tools).
- Per-stage chains are configured by `LLM_RESEARCH_CHAIN`, `LLM_WRITE_CHAIN`,
  and shared `LLM_CHAIN`; default is `openclaw` only.
- `research` only runs providers with `supports_search=True` (currently
  OpenClaw, which supplies `web_search` + `web_fetch`). Plain models are skipped
  there so they cannot invent SERP details.
- `write` may use any provider. OpenClaw sends a large agent payload, so prefer
  cheaper providers first and keep OpenClaw last as a fallback.
- Call through `llm.chat(stage=..., ...)`; never call a provider URL directly.
- Transient failures retry once on the same provider with backoff; permanent
  failures (bad key, 413 token limit, other 4xx) move to the next provider.
- If a chain fails: research degrades to its deterministic template; write
  fails that article. Token usage is reported via `usage_summary()`.

OpenClaw setup requirements (operator side): gateway HTTP endpoint enabled,
token set, and the agent allowed to use `web_search` and `web_fetch`. A model
must be configured and permitted for the agent; if OpenClaw rejects the model
with HTTP 400, live research/write calls fail until the model permission is
fixed or another provider is configured.

---

## Unsplash (`UNSPLASH_ACCESS_KEY`)

**Where:** `app/clients/unsplash.py`.

**Patterns:**

- Call `fetch_cover(cfg, *queries)` with the draft's image query and the site's
  fallback queries.
- A missing key, no results, or upstream failure returns `None`; the draft is
  still published without a cover.
- Never block a run or raise a fatal error for an image failure.

---

## Target site API

**Where:** `app/publish.py`; contract in `context/architecture.md` and
`README.md`; token on `sites.api_token`.

**Patterns:**

- Send `POST` JSON to the site's `api_url` (or documented `<SLUG>_API_URL`
  override) with `Authorization: Bearer <token>`, `Content-Type: application/json`,
  and an idempotency key.
- Payload defaults to a draft and omits `is_published`; `--publish` adds
  `"is_published": true` for sites that support immediate publication.
- Fold the TL;DR into the leading `content` blockquote and send `faqs` as a
  list; custom-axis sites receive resolved entity keys in `scope`.
- Handle statuses as the contract specifies: 200/201 created, 409
  skipped-duplicate, 401/403 failed without retry, 429/5xx retried, other 4xx
  failed without retry.
- Validate category (legacy sites) or at-least-one-axis scope before sending.

---

## Standard library patterns

- `dataclasses` for immutable model/config values.
- `argparse` for CLI parsing in `main.py` and `app/seed_site.py`.
- `re` for parsing with module-level compiled patterns where reused.
- `pathlib.Path` for local files; `encoding="utf-8"` on text reads/writes.
- `__future__.annotations` at the top of Python modules.
