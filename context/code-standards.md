# Code Standards

Implementation rules for this repository. Follow them in every session unless
the task explicitly changes the rule.

## Engineering Mindset

- Read the context files and relevant module docs before changing code.
- Keep scope tight: implement only what the requested change needs.
- Prefer clear, small functions and explicit data flow over clever abstractions.
- Every behavior change needs an offline test that proves it.
- Preserve existing degradation behavior: optional research, image, and quality
  features should not block an otherwise valid run.
- If one corrective prompt does not fix the same problem, stop and run `/recover`.

## Work From the Repo Root

The Python application lives at the repository root. Use the project virtual
environment when present:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python main.py --dry-run --keyword "Kenya electronics duties" --country KE
```

There is no frontend build or lint command in this repo.

## Site-Agnostic Pipeline Rules

This is the most important architectural rule:

- Do not hardcode DutyPricing or ClearTariff names, URLs, voices, categories,
  charge names, thresholds, or link layouts in shared pipeline code.
- Read site-specific values from `Site`, `SiteData`, `Refs`, and `Vocab`.
- `Vocab` defaults exist only for backward compatibility; a site's explicit
  row values win.
- Only include scope axes that are actually set. Never send or prompt with
  blank placeholder axes.
- Facts and percentages must come from the site's validated facts file. Never
  let the model invent numbers or rates.
- Internal links must use the site's link layout and published posts from its
  facts file; external links must come from the site's allow-listed sources.
- Keep the keyword ledger gate before any cluster, research, model call, or
  publish request. Record keywords only after a confirmed save, never after a
  dry-run, rejection, or failure.
- Posts default to drafts; omit `is_published` unless the operator explicitly
  passes `--publish`. A supplied publish flag must be boolean, and publication
  timestamps must always be server-generated.
- The bot must not write directly to a target site's database. Use the site API
  contract in `context/architecture.md` and the README.

## Python Style

- Use type hints for public functions and non-obvious local structures.
- Start files with `from __future__ import annotations`; use modern union
  syntax (`str | None`, `list[...]`, `tuple[...]`).
- Prefer frozen dataclasses for immutable domain values (`Site`, `Draft`,
  `Config`, `ResearchResult`, etc.).
- Use `pathlib.Path` for filesystem paths and `encoding="utf-8"` for text I/O.
- Keep parsing/coercion helpers pure where possible so they can be unit-tested
  without network or database access.
- Match surrounding formatting and naming (`_private_helpers` for internals).
- Do not add `TODO` comments or dead compatibility code.

## Comments and Docstrings

This codebase explains intent heavily and should stay that way:

- Every module starts with a docstring describing its responsibility and key
  invariants.
- Public classes and functions have docstrings that explain behavior, failure
  modes, and why non-obvious decisions exist.
- Inline comments explain **why**, not what the line already says.
- Keep docstrings updated when behavior or contracts change.

## Configuration and Secrets

- `.env` is loaded once in `config.py` with `override=False`; read settings
  through `Config.load()` and validate at the point of use with `Config.require()`.
- Keep environment access in `config.py`. The documented per-site endpoint
  override (`<SLUG>_API_URL`) belongs in `app/sites.py`.
- Site API bearer tokens live on the `sites.api_token` database column, not in
  `.env`.
- Never commit real keys or tokens. Update `.env.example` and docs when adding
  or changing a setting.
- Never print secrets or full authorization headers in errors or logs.

## Database Rules

- The bot's own database uses SQLAlchemy Core in `app/store.py` (no ORM).
- Production is MySQL via PyMySQL; tests use in-memory SQLite. Keep SQL portable
  and enable SQLite foreign keys in `make_engine()`.
- `ensure_schema(engine)` must remain idempotent and upgrade existing tables
  when new columns are added (for example `sites.api_token`).
- Preserve foreign keys and `ON DELETE CASCADE` from sites to references and
  keywords.
- Keep `keywords` flat and normalized: one row per `(site_slug, keyword)` with
  `kind` and `parent_keyword_id`; do not reintroduce packed keyword lists.
- The pipeline reads site/reference rows and reads+writes keyword rows only.

## HTTP and Error Handling

- Always pass explicit timeouts to external HTTP calls.
- Retry only transient failures (network errors, 429, 5xx, malformed/empty LLM
  replies). Do not retry permanent failures such as 401/403 or other 4xx.
- Route model calls through `app/clients/llm.py` and draft delivery through
  `app/publish.py`; do not add ad-hoc provider or publish HTTP code.
- Use custom exceptions with context (`SiteError`, `DataError`, `FetchError`,
  `LedgerError`, `LLMError`) and chain with `from err`.
- Never use empty `except` blocks. User-facing failures should be concise and
  actionable without exposing credentials.
- Required failures (missing site, invalid facts, write failure) fail clearly;
  optional failures (cover image, research, quality issues) degrade and are
  visible in the run trace.

## Generation and Content Quality

- Prompts are assembled from the site profile, vocabulary, references, facts,
  and only the supplied scope axes.
- Research uses only search-capable providers. A non-search model must never be
  asked to invent SERP details.
- Preserve the structured draft contract: title, meta description, Markdown
  content, TL;DR, keyword cluster, and FAQs.
- Keyword placement is a hard contract across all generated blogs: the exact
  target keyword (case-insensitive contiguous phrase) must appear naturally in
  the distinct editorial `title` (never just the keyword itself), the
  `meta_description`, the `tldr` Quick answer first paragraph, and the first
  Markdown heading of `content` (or the title when content has no heading).
  Invalid placements retry with one targeted nudge naming every violation and
  fail the keyword after retries instead of publishing.
- Meta descriptions aim for 120-155 characters with the keyword/hook
  front-loaded within ~110 characters; `quality.py` flags length/front-loading
  advisories and Quick answer keyword presence, while hard placement is
  enforced in `writer.py`.
- Quality checks in `app/generation/quality.py` are advisory (including Quick
  answer keyword presence and meta length/front-loading) but drive the
  auto-fix loop; a draft still imperfect after `MAX_FIX_ATTEMPTS` is sent with
  issues in the trace, not silently dropped.
- `app/publish.py` folds the TL;DR into the leading blockquote without
  duplicating an existing quick-answer block and validates scope/category
  before sending.

## Testing Rules

- Tests are offline: no real database, network, model endpoint, or target site
  calls.
- Use in-memory SQLite through `tests/helpers.py` and `monkeypatch` for HTTP or
  model calls.
- Add focused tests for pure helpers (parsing, coercion, links, quality,
  keywords) and end-to-end pipeline tests for flow changes.
- Include regression coverage for bugs and new failure/fallback paths.
- Use the full suite as the baseline check:

```bash
.venv/bin/python -m pytest -q
```

## Dependencies and Documentation

- Third-party packages are pinned to compatible major ranges in
  `requirements.txt`; bump them deliberately.
- Before using a library, read `context/library-docs.md`; when adding a new
  dependency or service pattern, update both `requirements.txt` (if needed) and
  `context/library-docs.md`.
- Update `context/progress-tracker.md` after every feature and keep README and
  context docs in sync with code changes.

## UI Rules

Not applicable. This repository has no frontend, CSS, Tailwind, shadcn, or UI
components. Do not introduce UI code unless the task explicitly adds a
frontend and updates `ui-tokens.md`, `ui-rules.md`, and `ui-registry.md`.
