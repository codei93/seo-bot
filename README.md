# DutyBridge SEO Bot

A Python bot that writes import-tax blog drafts for DutyBridge.

Each run reads the **live niche** from Supabase — the active `countries` and
their real `tax_rates` (import duty / VAT / excise / levy) — then, per keyword,
runs a structured multi-stage pipeline: it builds a keyword cluster, gathers
internal/external links, researches the SERP with an **OpenClaw agent** (DeepSeek
V4 Flash via opencode, `web_search` tool), and writes a voice-matched article
grounded in those exact figures — with a TL;DR, a keyword cluster, and a 6–8
entry FAQ. It pulls a cover image from **Unsplash** and inserts the result into
`blog_posts` as a **draft** (`is_published = false`) for human review before it
goes live.

Two modes:

- **CLI mode** — supply `--keyword` and `--country` together to write about a
  specific topic.
- **DB mode** — no arguments; pulls the next unused keyword from the
  `seo_keywords` table.

> The full design spec lives in [`_docs/seo-bot-plan.md`](_docs/seo-bot-plan.md);
> the richer-pipeline upgrade is in
> [`_docs/brief-pipeline-upgrade-plan.md`](_docs/brief-pipeline-upgrade-plan.md).

---

## How it works

```
read countries + categories + tax_rates (service-role, bypasses RLS)

per keyword/country target (7-stage pipeline, printed live):
  [1] cluster       build_cluster or custom secondary   → 4-6 phrases
  [2] links         build_links     → 3-5 internal (from DB) + 2-3 external
                                       (allow-list) — exact URLs, no hallucination
  [3] research      research_serp   → web_search agent → {format, word_count,
                                       h2_topics, paa_questions} (deterministic
                                       fallback if search fails)
  [4] write draft   generate_draft  → agent writes the article: title, meta,
                                       content, tldr, keyword_cluster, faqs[6-8],
                                       grounded in the real rates + brand voice
  [5] cover image   fetch_cover     → Unsplash hero for the draft's image_query
  [6] publish       publish_draft   → resolve FKs, dedupe by slug, fold TL;DR
                                       into body, INSERT is_published=false
  [7] mark used     upsert + mark is_used=true in seo_keywords
```

The niche ("only Supabase countries × import-tax topics") is enforced in the
**prompt** (allowed country list + topic scope are injected) and **post-filtered**
on insert (a draft whose category isn't a real `categories` row is rejected).
The percentages come from the DB, not the model — research only adds freshness.

**Two agent calls, not one:** research (with `web_search`) and writing are split
so each has a small, reliable JSON contract — important for the weaker local
model. Non-critical fields soft-degrade rather than failing the run (a short
keyword cluster falls back to the Python one, a missing TL;DR is derived from the
body, FAQs accept ≥3 on the retry pass), and every fallback is surfaced in the
progress trace.

**Brand voice** comes from `references/*.md` (voice, banned words, the "AI tells"
checklist, brand facts, a story/opinion bank, and the external-link allow-list).
The loader injects *distilled* rules into the prompt — never whole files — to
respect the model's token budget. Edit those files to tune the voice; no code
change needed.

**Links** are deterministic: internal URLs are built from the resolved country
and a query of existing `blog_posts` (so they're guaranteed real), external URLs
come only from `references/sources.md`. Anything the model links to that isn't on
the supplied set is stripped before insert.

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
| `FAQS_COLUMN_ENABLED` | `false` until the client repo ships the `faqs` column (see below) |

---

## Structured FAQs (`faqs` column)

The bot generates a 6–8 entry FAQ per post. To persist it, the client repo must
add a `faqs jsonb` column to `blog_posts`:

```sql
alter table blog_posts add column faqs jsonb not null default '[]'::jsonb;
```

Until that migration ships, keep `FAQS_COLUMN_ENABLED=false` — the flag gates
whether the insert writes the column, so leaving it off avoids failing every
insert against a column that doesn't exist yet. The TL;DR needs no column: it is
folded into `content` as a leading `> **TL;DR**` blockquote. After the migration,
set `FAQS_COLUMN_ENABLED=true` and have the client render the FAQ block +
`FAQPage` JSON-LD.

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

# With custom secondary keywords (comma-separated)
python3 main.py --publish --keyword "Electronics import duty in South Africa" --country ZA --category electronics --secondary-keywords "electronics VAT ZA,how much is duty on electronics in ZA,ZA customs electronics"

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

Offline unit tests (no network / DB) cover slug generation, read-time, category
resolution, JSON-draft parsing (incl. FAQs / TL;DR / cluster coercion + link
stripping), SERP-research parsing and fallback, the reference loader, the keyword
cluster, link building/validation, and the row builder:

```bash
pytest
```

For an end-to-end check without writing to the DB:

```bash
python3 main.py --dry-run --keyword "Kenya electronics import duty 2026" --country KE
```

The dry-run prints the full 7-stage trace plus the draft's title, TL;DR, cluster,
FAQ questions, and link counts.
