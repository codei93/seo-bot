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

- **CLI mode** — supply `--keyword` plus at least one of `--country` /
  `--provider` to write about a specific topic.
- **DB mode** — no arguments; pulls the next unused keyword from the
  `seo_keywords` table.

### Three scope axes

`blog_posts.country_id`, `category_id`, and `provider_id` are all nullable, so a
post can be scoped by any combination of the three:

| Scope | Example | Grounding |
| --- | --- | --- |
| country (+ category) | "Electronics import duty in Kenya" | that country's real `tax_rates` |
| provider only | "Does AliExpress charge import duty?" | the landed-cost **formula**, no percentages |
| provider + country | "AliExpress electronics duty in Kenya" | that country's real `tax_rates` |

The middle row is the important one. A duty percentage is only authoritative for
one jurisdiction, so a post that spans countries is given **no** figures and the
prompt explicitly forbids stating any (including "typical" or "around X%"). It
explains the landed-cost formula and sends the reader to the calculator instead.
Its worked example uses clearly-labelled hypothetical rates.

> The full design spec lives in [`_docs/seo-bot-plan.md`](_docs/seo-bot-plan.md);
> the richer-pipeline upgrade is in
> [`_docs/brief-pipeline-upgrade-plan.md`](_docs/brief-pipeline-upgrade-plan.md).

---

## How it works

```
read countries + categories + providers + tax_rates (service-role, bypasses RLS)

per keyword target (7-stage pipeline, printed live):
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
  [6] publish       publish_draft   → resolve FKs (country/category/provider,
                                       any may be null), dedupe by slug, fold
                                       TL;DR into body, INSERT is_published=false
  [7] mark used     upsert + mark is_used=true in seo_keywords
```

The niche ("only Supabase countries × import-tax topics") is enforced in the
**prompt** (allowed country list + topic scope are injected) and **post-filtered**
on insert (a draft whose category isn't a real `categories` row is rejected —
unless the post was never category-scoped, where an empty category is the
contract being met). A draft with no country, category, *and* provider is
rejected outright: it would be filed nowhere. The percentages come from the DB,
not the model — research only adds freshness.

Every stage takes the scope axes as optional, and the prompts are assembled from
only the axes that are set. A missing axis is *omitted* rather than sent as an
empty field: a bare `Target country:` line reads to a weak model as a blank to
fill in, and it will invent one.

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
the supplied set is stripped before insert. A provider-only post has no country
page to link to (the client routes `/{code}`, not providers), so its related
links come from other posts about the same provider, and its external sources are
the `## Global` allow-list entries rather than one country's revenue authority.

---

## Prerequisites (one-time)

### 1. Repair / install OpenClaw

OpenClaw is the default provider and the only one that can run `web_search` for the
research stage. If you only use other providers for writing, you still want it for
research (see *LLM providers & fallback chain* below).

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

## LLM providers & fallback chain

All model calls go through `app/clients/llm.py`, one client for every
OpenAI-compatible backend (OpenClaw, DeepSeek, Gemini's OpenAI-compatible
endpoint, OpenRouter, Groq, a local Ollama). Providers are configuration, not
code. Each pipeline stage has its own ordered chain:

| Stage | Needs | Default chain |
| --- | --- | --- |
| `research` | `web_search` — only providers marked search-capable (OpenClaw) are used | `openclaw` |
| `write` | a plain completion — any provider | `openclaw` |

**With no `LLM_*` variables set, behaviour is unchanged: OpenClaw only.** To cut
cost, add a cheap provider and put it first in the write chain:

```bash
LLM_PROVIDERS=deepseek,openrouter
LLM_DEEPSEEK_BASE_URL=https://api.deepseek.com
LLM_DEEPSEEK_API_KEY=...
LLM_DEEPSEEK_MODEL=deepseek-chat
LLM_OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
LLM_OPENROUTER_API_KEY=...
LLM_OPENROUTER_MODEL=<a :free model id>
LLM_WRITE_CHAIN=deepseek,openrouter,openclaw   # OpenClaw last: heavy agent overhead
```

(See `.env.example` for every setting. Check each provider's current model names,
rate limits and pricing before relying on them.)

How a call behaves:

- **Transient errors** (timeout, network error, HTTP 429/5xx, empty or malformed
  reply) retry once on the same provider with backoff, honouring `Retry-After`.
- **Permanent errors** (bad key, any other 4xx such as a token-limit 413) move
  straight to the next provider.
- If the whole chain fails, the error lists every provider and why. A failed
  *research* stage degrades to the built-in template; a failed *write* stage
  fails that article.
- Token usage is tallied per provider and printed at the end of each run.

Because OpenClaw is the only search-capable provider today, removing it from the
research chain means research uses the template (no live SERP data) until the
competitor-reading step replaces agent search.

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

## DB migrations

Run these migrations (all live in the client repo) before using the bot:

```bash
# Apply via Supabase dashboard or CLI, in order:
# client/supabase/migrations/20260627170000_create_seo_keywords.sql   (DB mode)
# client/supabase/migrations/20260804000000_add_provider_id_to_blog_posts.sql
# client/supabase/migrations/20260804000100_add_provider_id_to_seo_keywords.sql
```

The last two add the `provider_id` axis. Without them a provider-scoped run
fails on insert (`blog_posts` has no such column) — country-scoped runs are
unaffected.

---

## Usage

```bash
# CLI mode — --keyword plus --country and/or --provider
python3 main.py --keyword "Kenya electronics duties 2026" --country KE
python3 main.py --keyword "Kenya electronics duties 2026" --country KE --category electronics
python3 main.py --keyword "Kenya electronics duties 2026" --country KE --keyword "Nigeria electronics duties 2026" --country NG

# Provider-only — applies to every market, no percentages quoted
python3 main.py --keyword "Does AliExpress charge import duty" --provider AliExpress

# Provider + country — a marketplace post grounded in one country's real rates
python3 main.py --keyword "AliExpress electronics duty in Kenya" --provider AliExpress --country KE --category electronics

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

# Error — a keyword needs a subject, and a scope flag needs a keyword
python3 main.py --keyword "Kenya electronics duties 2026"  # error (no --country/--provider)
python3 main.py --country KE         # error (no --keyword)
python3 main.py                       # error if no unused keywords in DB
```

Keyword rows can be seeded directly in Supabase (`seo_keywords` table) with the
target keyword and any combination of `country_id`, `category_id`, and
`provider_id` — a provider-only row leaves the other two null. A row with all
three null is skipped (nothing to write about). Once used the row is marked
`is_used = true` and will not be picked again.

By default drafts land with `is_published = false`, so they do **not** appear on
the public site until someone flips `is_published = true` (and sets
`published_at`) in Supabase. Pass ``--publish`` to set them live immediately:

---

## Tests

Offline unit tests (no network / DB) cover slug generation, read-time, category
resolution, JSON-draft parsing (incl. FAQs / TL;DR / cluster coercion + link
stripping), SERP-research parsing and fallback, the reference loader, the keyword
cluster, link building/validation, the row builder, and the three scope axes
(`test_provider.py` — a provider-only post through the whole pipeline, plus the
guarantee that such a post quotes no percentages), and the LLM provider chain
(`test_llm.py` — config parsing, retry/backoff, fallback order, the
search-capable rule for research):

```bash
pytest
```

For an end-to-end check without writing to the DB:

```bash
python3 main.py --dry-run --keyword "Kenya electronics import duty 2026" --country KE
```

The dry-run prints the full 7-stage trace plus the draft's title, TL;DR, cluster,
FAQ questions, and link counts.
