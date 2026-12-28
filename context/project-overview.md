# Project Overview

SEO Bot ("DutyBridge SEO bot") is a Python CLI that writes SEO blog posts for
one or more sites and sends each post to that site's API as a draft by default
for human review, or as published with an explicit `--publish`. It was built
for DutyPricing and now supports multiple sites through database-backed site
profiles. It is a content-generation backend, not a website or admin UI.

## What It Does

For each requested keyword target, the bot:

1. Loads the selected site's profile, references, and facts file.
2. Checks the site's keyword ledger before doing any generation work.
3. Builds a keyword cluster and a set of verified internal/external links.
4. Researches the ranking competition with a search-capable agent.
5. Writes a structured draft grounded in the site's facts and brand voice.
6. Grades the draft, runs a small auto-fix loop, and fetches a cover image.
7. Sends the result to the site's API as an unpublished draft by default, or
   with `"is_published": true` when the operator passes `--publish`.

Draft mode is the default and preserves human review. `--publish` is an explicit
opt-in that immediately publishes every post in the run on supporting sites.

## Core Pipeline

The operator provides `--keyword` plus at least one scope axis, and optionally
`--site`, `--secondary-keywords`, `--limit`, `--publish`, and `--dry-run`.

0. **Ledger gate** — reject the keyword immediately if it, or any requested
   secondary keyword, was already used on that site in any role. Rejected,
   failed, and dry-run attempts are not recorded.
1. **Cluster** — deterministic Python builds 4–6 same-intent phrases, or the
   operator supplies custom secondary keywords.
2. **Links** — build 3–5 internal and 2–3 external links from the site's own
   facts file and reference allow-lists; strip any unsupplied links from the
   final draft.
3. **Research** — a search-capable agent searches the keyword, fetches the top
   1–5 organic results, and reports their common structure plus a
   `competitor_gap`. If this fails, the pipeline degrades to a deterministic
   template with `pages_read=0`.
4. **Write** — the model produces a structured draft with a hard keyword
   placement contract: the exact target keyword must appear naturally in a
   distinct editorial title, the 120–155 character meta description
   (front-loaded within ~110 characters), the TL;DR Quick answer first
   paragraph, and the first heading (or title when content has no heading).
   Invalid placements retry with one targeted nudge naming every issue and
   fail the keyword after three attempts. `quality.evaluate` checks facts
   grounding, Quick answer keyword presence, meta length/front-loading, banned
   words, length, link counts, and invented percentages; issues trigger up to
   two advisory revision turns.
5. **Cover image** — Unsplash supplies a hero image URL when available; a
   missing image does not block the draft.
6. **Publish** — validate scope/category, fold the TL;DR into the Markdown body,
   and POST the draft to the site's API with the site's bearer token.

## Scope Model

A post can be scoped by up to three optional axes from the site's facts file.
Sites without custom `axes` use the legacy DutyPricing shape:

- `--country` (plus optional `--category`) — grounded in that country's real
  facts.
- `--provider` alone — applies across markets; no percentages are quoted.
- `--provider` + `--country` — marketplace topic grounded in that country's
  real rates.

Sites that declare `axes` in `site.json` (e.g. VisaViewing's `origin`,
`destination`, `visa_type`) get a repeatable `--<flag>` CLI argument per axis
and use the generic scope pipeline. Entity keys are sent to the site API in
`scope`; omitted axes are not represented as blank fields. A target with no
scope axis is rejected, as is a category-scoped draft whose category the site
does not carry.

## Sites and Data

All site-specific settings live in the bot's **own** database, not in shared
code and not in a target site's database:

- `sites` — identity, author, intro, topic scope, CTA, image fallbacks, link
  layout, vocabulary terms, API URL and bearer token, and facts-file location
  (`about_file_path`).
- `site_references` — path or URL for each reference kind (`voice`, `stats`,
  `sources`, `stories`, `opinions`, `humour`).
- `keywords` — every keyword used on a site, linked to its post and tagged
  `primary` or `secondary`.

The `uploads/dutypricing/` and `uploads/visaviewing/` folders are the
version-controlled seed sources for those site profiles and references; the
running bot reads the database rows, not those folders directly. A site's facts file is a schema-1
JSON document containing `axes`, `facts`, and published `posts`; the loader
rejects malformed data and warns when the file is over 30 days old.

Every site's facts file is written or generated outside the bot and stored at
its `about_file_path`; update it when rates change or new posts go live. The
bot itself does not connect to any target site's database.

## Primary Entry Points

- `main.py` — CLI and pipeline orchestration.
- `app/seed_site.py` — upsert a site and its reference rows from a
  `site.json`-shaped folder.
- `tests/` — offline pytest suite using in-memory SQLite and mocked network and
  model calls.

## Non-Goals and Guardrails

- No frontend, admin panel, Tailwind, or UI component system exists in this
  repository. The `ui-*.md` context files are not-applicable placeholders.
- The bot must not write directly to a target site's database; all publication
  goes through the site API endpoint described in `context/architecture.md`.
- The bot must not publish live posts, invent facts or percentages, or bypass
  the keyword ledger.
- Site-specific names, vocabulary, URLs, and voice must come from the `Site`
  object and its data, not hardcoded branches in the shared pipeline.
- The bot has no Supabase/target-site database exporter; facts files are
  supplied externally. The bot's only database is its own MySQL/SQLite store.

## Reference Docs

- `README.md` — full usage, setup, database, provider-chain, and testing guide.
- `context/architecture.md` — module map, storage boundaries, and API contract.
- `context/code-standards.md` and `context/library-docs.md` — implementation
  conventions and library patterns.
