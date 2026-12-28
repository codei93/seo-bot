# Architecture

## System Shape

SEO Bot is a Python application with four boundaries:

- **Operator CLI** (`main.py`) — parses arguments, loads a site, runs each
  target through the pipeline, and prints a live trace.
- **Bot database** (`app/store.py`) — the bot's own MySQL database in
  production, accessed through SQLAlchemy Core. Tests use in-memory SQLite with
  the same schema. Holds sites, references, and the keyword ledger.
- **Site-supplied content** — the facts file (`about_file_path`) and markdown
  reference files, each stored as a local path or HTTP(S) URL.
- **External services** — LLM/agent providers for research and writing,
  Unsplash for cover images, and the target site's blog-post API.

There is no web server, frontend, scheduler, or background worker in this
repository.

## Repository Map

```text
main.py                    CLI entry point and per-target orchestration
config.py                  Loads .env once; Config + ProviderConfig dataclasses
requirements.txt           Pinned-compatible Python dependencies
.env.example               Documented environment variables (no secrets)
README.md                  Operator/developer guide
uploads/<slug>/              Version-controlled seed profile, references, facts
app/
  models.py                Shared dataclasses: Country, Category, Provider,
                           TaxRate, ArticleContext, Draft, ResearchResult,
                           Link, LinkContext, KeywordTarget
  store.py                 SQLAlchemy Core tables and CRUD helpers
  sites.py                 Loads a Site row + references; Site/Vocab/PageLink
  facts.py                 Parses and validates schema-1 facts JSON
  remote_file.py           Local-path vs HTTP(S) file reader
  ledger.py                Keyword conflict checks and confirmed-use recording
  publish.py               Draft/published payload assembly and API delivery
  seed_site.py             Upserts site/reference rows from seed files
  clients/
    llm.py                 Provider-agnostic LLM client + fallback chains
    unsplash.py            Cover-image lookup with graceful fallback
  generation/
    keywords.py            Normalisation, context helpers, keyword checks,
                           hard keyword-placement contract, FAQ backfill
    links.py               Deterministic link building, stripping, counting
    references.py          Loads and distils site reference markdown
    prompts.py             System/user prompts and revision nudges
    research.py            Keyword cluster + competitor SERP/page research
    writer.py              Draft JSON extraction/coercion, model write loop,
                           hard keyword-placement contract, structural retries,
                           quality auto-fix loop
    quality.py             Post-write checks and issue nudge generation
tests/                     Offline pytest suite and fixtures
```

## Data Flow

```text
Config.load()
  -> store.make_engine(cfg.db_url) + store.ensure_schema(engine)
  -> sites.resolve_site(engine, --site)          Site + Vocab + reference paths
  -> facts.load_data(site)                        SiteData (axes/facts/posts)
  -> ledger.load_ledger(engine, site.slug)        gate before any model call
  -> per target:
       research.build_cluster(...)                deterministic cluster
       links.build_links(...)                     internal + external allow-list
       research.research_serp(...)                search-capable LLM provider
       references.refs_for(site)                  distilled brand/source rules
       writer.generate_draft(...)                 LLM write/retry/auto-fix
       quality.evaluate(...)                      graded inside writer loop
       unsplash.fetch_cover(...)                  optional image URL
       publish.publish_draft(...)                 POST draft (or published) to API
       ledger.record(...)                         only after confirmed save
```

A research failure degrades to a deterministic `ResearchResult`; a write
failure (including any draft that still breaks the keyword-placement contract
after retries) fails that article; a publish failure/duplicate is surfaced in
the result and never writes the ledger. Quality issues are reported but do not
block sending an otherwise valid draft.

## Storage Architecture

### Bot database

`app/store.py` defines three tables with SQLAlchemy Core, deliberately without
an ORM:

- `sites(slug PK, name, author, base_url, intro, topic_scope, cta,
  image_fallbacks JSON, links JSON, vocab JSON, axes JSON, api_url, api_token,
  about_file_path)`
- `site_references(id PK, site_slug FK->sites.slug CASCADE, kind, file_path,
  unique(site_slug, kind))`
- `keywords(id PK, site_slug FK->sites.slug CASCADE, keyword,
  keyword_normalized, kind, parent_keyword_id, post_url, published_at, ...)`

`ensure_schema()` uses idempotent `create_all` and portable SQL only. MySQL
enforces foreign keys natively; SQLite connections enable `PRAGMA
foreign_keys=ON`. Site and reference rows are operator-managed; the pipeline
only reads them. The pipeline reads and writes `keywords`, and only after the
site API confirms a new post.

### Site files

- **Facts file:** `sites.about_file_path` points to local JSON or an HTTP(S)
  URL. `app/facts.py` validates schema version, axis keys, duplicate entity
  keys, facts, posts, and scope references. No partial load on malformed data.
- **References:** `site_references.file_path` points to markdown files for
  voice, banned words, sources/allow-list, stories, opinions, humour, and stats.
  `app/generation/references.py` distils rules into prompts instead of injecting
  whole files.
- **Version-controlled seed files:** `uploads/<slug>/site.json`,
  `uploads/<slug>/references/`, and `uploads/<slug>/data.json` are seed/operator
  artifacts. `app.seed_site` copies profile + references into the database; the
  bot reads database rows at runtime.
- **Custom axes:** a site can declare its own scope axes in `site.json`'s
  `axes` map. The CLI exposes a repeatable `--<flag>` flag per axis; scope
  targets resolve entities by key/name/attrs.code from `data.json`, and the
  generic pipeline (`build_scope_context`, `build_scope_links`,
  `research_scope_serp`, `scope_*_prompt`, `publish_scope_draft`) sends the
  resolved keys as `scope`. Sites without `axes` keep the legacy
  country/category/provider path unchanged.

### Target site boundary

The bot has no target-site database credentials. `app/publish.py` POSTs JSON to
the site's `api_url` (overridable by `<SLUG>_API_URL`) with
`Authorization: Bearer <sites.api_token>`, an idempotency key, and a payload
that omits `is_published` for drafts. With `--publish`, it adds
`"is_published": true`; the site maps `scope` entity keys to its own records and
either stores an unpublished draft or publishes with a server-generated
timestamp. The request/response contract is summarized in
`context/project-overview.md`, `context/library-docs.md`, and the README.

## Configuration and Providers

`config.py` loads `.env` once with `override=False` (real environment wins) and
exposes one `Config` object. Secrets and run-wide options live in environment
variables; per-site secrets such as `api_token` live on the site row. Unknown or
missing required settings fail at `Config.require()` at the point of use.

`Config` also builds an ordered list of `ProviderConfig` entries and per-stage
fallback chains:

- `research` uses only providers with `supports_search=True` (currently the
  OpenClaw agent gateway, which can run `web_search` and `web_fetch`).
- `write` may use any OpenAI-compatible provider.

All model HTTP traffic goes through `app/clients/llm.py` (`chat(stage=...)`).
Transient failures retry once with backoff (honouring numeric `Retry-After`);
permanent 4xx errors move to the next provider. Usage is tallied per provider
for the end-of-run report.

## Error Handling and Invariants

- Custom runtime exceptions identify the failing layer: `SiteError`, `DataError`,
  `FetchError`, `LedgerError`, `LLMError`, `PublishResult` statuses.
- Research and quality checks soft-degrade and report issues in the trace.
- The pipeline never invents facts: facts, rates, link URLs, and brand voice
  come from validated site data and references.
- Prompt construction omits absent axes rather than emitting blank fields.
- All network tests use mocks; tests never require MySQL, Unsplash, LLM
  endpoints, or a real target site.
- UI layers, CSS, JavaScript, and browser code are out of scope for this repo.
