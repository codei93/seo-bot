# UI Registry

## No UI Components

This repository contains no frontend components, pages, or design-system
assets. There is nothing to register and no component patterns to match.

## Operator Surfaces

| Surface | Location | Notes |
| --- | --- | --- |
| CLI | `main.py` | Generates drafts or published posts (`--publish`), prints live stage trace, supports `--dry-run`, repeatable `--keyword`/`--country`/`--category`/`--provider`/`--title`, and `--secondary-keywords`. Keyword-placement retries/failures, title validation errors, and draft/published mode appear in the existing live trace/error output; no new UI surface. |
| Site seeding CLI | `app/seed_site.py` | Upserts a site profile and references from files into the bot database. |

Rendered article pages are owned by the target sites outside this repository.

## Maintenance

This file stays intentionally minimal while seo-bot remains a backend/CLI
project. If a frontend or admin panel is added later, document every component
there with its file path and relevant styling conventions before adding more.
