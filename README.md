# DutyBridge SEO Bot

A Python bot that writes import-tax blog drafts for DutyBridge.

Each run reads the **live niche** from Supabase — the active `countries` and
their real `tax_rates` (import duty / VAT / excise / levy) — then, per keyword,
runs an **OpenClaw agent** (DeepSeek V4 Flash via opencode, with the `web_search`
tool) to research and write an article grounded in those exact figures. It pulls
a cover image from **Unsplash** and inserts the result into `blog_posts` as a
**draft** (`is_published = false`) for human review before it goes live.

Two modes:

- **CLI mode** — supply `--keyword` and `--country` together to write about a
  specific topic.
- **DB mode** — no arguments; pulls the next unused keyword from the
  `seo_keywords` table.

> The full design spec lives in [`../_docs/seo-bot-plan.md`](../_docs/seo-bot-plan.md).

---

## How it works

```
read countries + categories + tax_rates (service-role, bypasses RLS)

CLI mode (--keyword + --country):
  for each keyword/country pair:
    build_context     → that country's real rates + allowed categories
    pick_category     → explicit --category or random for that country
    generate_draft    → OpenClaw agent writes article about keyword
    fetch_cover       → Unsplash image for the draft's image_query
    publish_draft     → resolve FKs, dedupe by slug, INSERT is_published=false
    upsert keyword to seo_keywords, mark is_used=true

DB mode (no args):
    pull next unused keyword + country from seo_keywords
    if none → error and exit
    generate draft (same flow as above)
    mark keyword is_used=true
```

The niche ("only Supabase countries × import-tax topics") is enforced in the
**prompt** (allowed country list + topic scope are injected) and **post-filtered**
on insert (a draft whose category isn't a real `categories` row is rejected).
The percentages come from the DB, not the model — search only adds freshness.

---

## Prerequisites (one-time)

### 1. Repair / install OpenClaw

The installed copy may be broken (missing `kysely`). Reinstall and verify:

```bash
npm install -g openclaw@latest
openclaw doctor --fix
openclaw --version
```

### 2. Point OpenClaw at local Ollama + key-free web search

`llama3.1:8b` must be pulled (`ollama pull llama3.1:8b`). Then:

```bash
openclaw onboard --non-interactive --auth-choice ollama --accept-risk
openclaw configure --section web      # choose "duckduckgo" (key-free) or "ollama"
```

Ensure the default agent is allowed to use `web_search` (config tools:
allow `group:web` / `web_search`) and that its model resolves to
`ollama/llama3.1:8b`.

### 3. Enable the OpenAI-compatible HTTP endpoint + a token

In your OpenClaw config:

```json5
{
  gateway: {
    http: { endpoints: { chatCompletions: { enabled: true } } },
    auth: { mode: "token", token: "<choose-a-token>" },
  },
}
```

Start the gateway and note the host:port it binds:

```bash
openclaw gateway
```

### 4. Smoke-test the pieces

```bash
openclaw infer web search --query "Kenya import duty electronics 2026" --json
openclaw infer model run --model ollama/llama3.1:8b --prompt "Reply: pong" --json
```

If web search returns nothing, the agent still writes drafts grounded in the DB
rates — it just won't add fresh search context.

---

## Setup

```bash
cd seo-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill it in (see below)
```

Fill `.env`:

| Key | Where to get it |
| --- | --- |
| `SUPABASE_URL` | value of `NEXT_PUBLIC_SUPABASE_URL` in `../client/.env.local` |
| `SUPABASE_SERVICE_ROLE_KEY` | value of `SUPABASE_SERVICE_ROLE_KEY` in `../client/.env.local` |
| `OPENCLAW_GATEWAY_URL` | host:port from `openclaw gateway` (e.g. `http://127.0.0.1:18789`) |
| `OPENCLAW_GATEWAY_TOKEN` | the `gateway.auth.token` you set in step 3 |
| `UNSPLASH_ACCESS_KEY` | https://unsplash.com/developers → your app → Access Key |

---

## DB migration

Run this migration to create the `seo_keywords` table (needed for DB mode):

```bash
# Apply via Supabase dashboard or CLI
# File: client/supabase/migrations/20260627170000_create_seo_keywords.sql
```

---

## Usage

```bash
# CLI mode — --keyword + --country required together
python3 main.py --keyword "Kenya electronics duties 2026" --country KE
python3 main.py --keyword "Kenya electronics duties 2026" --country KE --category electronics
python3 main.py --keyword "Kenya electronics duties 2026" --country KE --keyword "Nigeria electronics duties 2026" --country NG

# DB mode — pulls next unused keyword from seo_keywords
python3 main.py                       # error if no unused keywords in DB

# Limit, dry-run, and publish work in both modes
python3 main.py --limit 1 --keyword "Kenya electronics duties 2026" --country KE
python3 main.py --dry-run             # DB mode, never writes to DB
python3 main.py --publish --keyword "Kenya electronics duties 2026" --country KE  # publish immediately

# Codes, names, slugs all work interchangeably
python3 main.py --keyword "Nigeria electronics duties 2026" --country Nigeria --category Electronics

# Error — must use both or neither
python3 main.py --keyword "Kenya electronics duties 2026"  # error (no --country)
python3 main.py --country KE         # error (no --keyword)
python3 main.py                       # error if no unused keywords in DB
```

Keyword rows can be seeded directly in Supabase (`seo_keywords` table) with the
target keyword, `country_id`, and optional `category_id`. Once used the row is
marked `is_used = true` and will not be picked again.

By default drafts land with `is_published = false`, so they do **not** appear on
the public site until someone flips `is_published = true` (and sets
`published_at`) in Supabase. Pass ``--publish`` to set them live immediately:

---

## Tests

Offline unit tests (no network / DB) cover slug generation, read-time,
category resolution, and JSON-draft parsing:

```bash
pytest
```
