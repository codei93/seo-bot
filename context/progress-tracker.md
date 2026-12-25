# Progress Tracker

Update this file after every completed feature. Any agent reading it should
immediately know what is done, what is in progress, and what comes next.

---

## Current Status

**Phase:** Editorial title keyword contract (`feat/editorial-title-keyword`)
**Branch:** `feat/editorial-title-keyword`
**Last completed:** Implemented the hard keyword-placement contract plus
optional exact editorial title overrides. Generated posts still require the
target keyword (case-insensitive contiguous match) in the distinct editorial
title, 120-155 character meta description (front-loaded within ~110 chars),
`tldr` Quick answer first paragraph, and first Markdown heading. `--title` is
optional, repeatable, and positionally aligned with `--keyword`: supplied
titles are validated before the ledger/model, override the model's title, and
survive retries, keyword backfill, and quality-fix rounds; missing titles keep
the LLM-generated path. Prompts, writer, CLI, models, tests, README, and
context docs updated.

**Next:** Commit verified changes on `feat/editorial-title-keyword`.

---

## Completed Features

| Feature | Status | Where |
| --- | --- | --- |
| Structured keyword pipeline (cluster, links, research, write, FAQs, publish) | Done | `main.py`, `app/generation/*`, `app/publish.py` |
| Provider-agnostic LLM client with per-stage fallback chains | Done | `config.py`, `app/clients/llm.py` |
| Site profiles, uniform facts files, references, API draft publishing | Done | `app/sites.py`, `app/facts.py`, `app/generation/references.py`, `app/publish.py` |
| Keyword ledger gate before all generation work | Done | `app/ledger.py`, `app/store.py` |
| Competitor research with real page reads and gap extraction | Done | `app/generation/research.py` |
| Quality checks and bounded auto-fix loop | Done | `app/generation/quality.py`, `app/generation/writer.py` |
| Database-backed sites, references, and keyword ledger | Done | `app/store.py`, `app/seed_site.py` |
| Second real site (`cleartariff`) with zero shared-code changes | Done | `uploads/cleartariff/`, `tests/test_second_site.py` |
| Site API tokens stored in `sites.api_token` | Done | `app/store.py`, `app/sites.py`, `app/publish.py`, `app/seed_site.py` |
| Removed Supabase export path, `_docs/`, and `data_source` field | Done | `app/`, `tests/`, `README.md`, `context/` |
| Project-level agent context and installed skills | Done | `AGENTS.md`, `context/`, `.agents/skills/`, `skills-lock.json`, `README.md` |
| Site asset folder renamed from `sites` to `uploads` | Done | `uploads/`, `README.md`, `app/seed_site.py`, `main.py`, `tests/`, `context/` |
| `.env.example` documents the working free OpenRouter provider fallback chain | Done | `.env.example` |
| Hard keyword-placement contract across title, meta description, Quick answer, and first heading with targeted retries and meta/Quick answer quality checks | Done | `app/generation/{prompts,writer,keywords,quality}.py`, `app/publish.py`, `README.md`, `tests/`, `context/` |
| Optional exact editorial title override via repeatable `--title`, with preflight validation and propagation through retries/backfill/quality fixes | Done | `main.py`, `app/models.py`, `app/generation/{prompts,writer}.py`, `README.md`, `tests/`, `context/` |

---

## Context Files

| File | Status | Notes |
| --- | --- | --- |
| `AGENTS.md` | Done | Required read order and non-negotiable rules. |
| `context/project-overview.md` | Done | Adapted to seo-bot purpose, pipeline, sites, and non-goals. |
| `context/architecture.md` | Done | Module map, storage, boundaries, providers, flow. |
| `context/ui-tokens.md` | Done (N/A) | No frontend or visual tokens in this repo. |
| `context/ui-rules.md` | Done (N/A) | No UI components; output Markdown rules noted. |
| `context/ui-registry.md` | Done (N/A) | No UI components; operator CLI surfaces listed. |
| `context/code-standards.md` | Done | Python, site-agnostic, DB, HTTP, test, and doc rules. |
| `context/library-docs.md` | Done | SQLAlchemy, PyMySQL, requests, providers, Unsplash, pytest. |
| `context/build-plan.md` | Done | Completed build phases, build rules, site onboarding. |
| `context/progress-tracker.md` | Done | Current status and verification baseline. |

---

## Verification

```bash
.venv/bin/python -m pytest -q
.venv/bin/python main.py --dry-run --keyword "Kenya electronics duties 2026" --country KE
```

Offline test suite covers the pipeline, database layer, providers, quality
checks, research, publishing contract, and both real site profiles without
network or MySQL. Latest baseline: `352 passed`. There is no frontend build or
lint step.

---

## Known Notes

- `uploads/dutypricing/data.json` is a tracked generated snapshot of DutyPricing's
  facts; refresh and commit it when rates change or new posts go live.
- Project-level agent skills live in `.agents/skills/` and are locked in
  `skills-lock.json`; restore them with `npx skills install`. They are optional
  contributor tooling and not required to run the bot or its tests.
- Live dry runs that use OpenClaw require an allowed model for the agent. As of
  2026-12-23, a local run using `opencode/deepseek-v4.1-flash-free` received
  HTTP 400 ("model is not allowed for agent 'main'"); update the OpenClaw
  configuration or set an allowed model/another provider. Offline tests are
  unaffected.
- The bot uses only its own MySQL/SQLite database; it has no Supabase or
  target-site database connection. Drafts are delivered solely through the
  site's API endpoint.
