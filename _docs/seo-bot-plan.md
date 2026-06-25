# Plan: DutyBridge SEO Bot (`seo-bot/`)

## Context

DutyBridge's blog drives SEO for the customs-duty calculator. Today blog posts
are hand-seeded via SQL migrations. We want a **Python-powered SEO bot** in
`seo-bot/` that, on each run:

1. Reads the live niche from Supabase — the **countries** and their **real
   `tax_rates`** (import duty / VAT / excise / levy) — so generated content is
   grounded in DutyBridge's own authoritative figures, not LLM guesses.
2. Uses an **OpenClaw agent** (running `llama3.1:8b` via Ollama) that
   **autonomously web-searches** import-tax keywords/trends scoped to those
   countries, then writes a blog draft.
3. Fetches a cover image from **Unsplash**.
4. Inserts the result into the `blog_posts` table **as a draft**
   (`is_published = false`) for human review before going live.

**Locked decisions** (from clarifying questions):
- LLM is **llama-driven via the OpenClaw agent** (not a raw Ollama call).
- Web search routes through **OpenClaw web search**.
- Niche = **countries in Supabase × import-tax topics** (duty, VAT, excise,
  levies, de-minimis, landed cost).
- Posts are inserted as **drafts** (`is_published = false`, `published_at = null`).

> Note on the request wording: the **plan/spec doc** lives in `_docs/`
> (`_docs/seo-bot-plan.md`, written as step 0). The **bot code** lives in
> `seo-bot/`. The Next.js app is under `client/` (table is `blog_posts`).

---

## Key facts established during exploration

- **Table is `blog_posts`** (not `posts`), in the hosted Supabase project.
  `country_id` / `category_id` are **UUID foreign keys** (not name strings).
  Insert shape: `title`, `slug` (unique, required), `content` (markdown,
  required), `meta_description?`, `cover_image_url?`, `author?`(def `DutyBridge`),
  `read_time_mins?`(def 5), `is_featured?`(def false), `is_published?`(def false),
  `published_at?`, plus optional `country_id` / `category_id`.
  Schema: `client/supabase/migrations/20260504083419_initial_schema.sql`.
- **RLS**: anon can only read published rows; **service-role key bypasses RLS**
  for inserts/reads. Service-role client pattern: `client/src/lib/supabase/admin.ts`.
- **Content rendering**: `client/src/app/[lang]/(site)/blog/[slug]/page.tsx`
  splits markdown on blank lines into `<p>` blocks (no full markdown parser yet).
  → Keep paragraphs separated by blank lines; headings render as plain text — fine.
- **Env keys** available in `client/.env.local`: `NEXT_PUBLIC_SUPABASE_URL`,
  `SUPABASE_SERVICE_ROLE_KEY` (reuse these values; do NOT import the file).
- **Ollama** works, `llama3.1:8b` is pulled (`localhost:11434`).
- **OpenClaw** (npm `openclaw@2026.6.9`, under nvm) is **currently broken** —
  every subcommand fails with `Cannot find package '.../node_modules/kysely'`.
  Only `--version` works. **Must be repaired before the bot can run** (Step 1).
- OpenClaw exposes web search **key-free** via DuckDuckGo or Ollama Web Search
  providers — no paid search key required.
- OpenClaw runs tool-enabled agent turns via the OpenAI-compatible endpoint
  `POST /v1/chat/completions` (`model: "openclaw"` → default agent). This is the
  cleanest Python integration. Docs:
  `.../openclaw/docs/gateway/openai-http-api.md`, `.../docs/tools/duckduckgo-search.md`.

---

## Prerequisites (one-time, user-run setup)

These are **manual setup commands** the user runs once; the plan documents them
in `seo-bot/README.md`. They are not executed by the bot.

```bash
# 1. Repair OpenClaw (fixes the kysely breakage)
npm install -g openclaw@latest
openclaw doctor --fix

# 2. Point OpenClaw at local Ollama + llama3.1, key-free web search
openclaw onboard --non-interactive --auth-choice ollama --accept-risk
openclaw configure --section web        # choose "duckduckgo" (key-free)

# 3. Ensure the default agent may use web search + can run llama3.1
#    (config-tools.md: allow group:web / web_search for the default agent;
#     set agent model to ollama/llama3.1:8b)

# 4. Enable the OpenAI-compatible HTTP endpoint + a gateway token, start gateway
#    gateway.http.endpoints.chatCompletions.enabled = true
#    gateway.auth.mode = "token", gateway.auth.token = <token>
openclaw gateway            # run/keep running; note the host:port it binds

# 5. Smoke-test search + model end to end
openclaw infer web search --query "Kenya import duty electronics 2026" --json
openclaw infer model run --model ollama/llama3.1:8b --prompt "Reply: pong" --json
```

The README will include a troubleshooting note: if `infer web search` returns no
results, the agent path falls back to DB-grounded topic generation (see Step 5).

---

## Directory layout (`seo-bot/`)

```
seo-bot/
  README.md            Setup (prereqs above), env, usage, --dry-run
  requirements.txt     supabase, requests, python-dotenv, python-slugify
  .env.example         Documented keys (below)
  .gitignore           .env, __pycache__/, .venv/
  config.py            Loads .env, constants (model id, posts-per-run, author)
  main.py              CLI entrypoint + orchestration loop, argparse (--dry-run,
                       --country, --limit)
  seo_bot/
    __init__.py
    supabase_client.py Service-role client factory (mirrors admin.ts env names)
    data.py            Reads countries/categories/tax_rates; resolves country_id
                       & category_id; checks slug existence; inserts blog_posts
    openclaw.py        Client for OpenClaw /v1/chat/completions (requests);
                       agent run helper returning assistant text
    keywords.py        Builds country×tax search context; (search happens inside
                       the agent turn, this module assembles the niche prompt)
    writer.py          Builds the system+user prompt, runs the agent, parses the
                       JSON draft it returns, validates fields
    images.py          Unsplash search → cover_image_url (+ download trigger,
                       attribution per Unsplash API terms)
    publish.py         Assembles the blog_posts insert row (draft), dedupes by
                       slug, writes via data.py
    prompts.py         System / user prompt templates (the niche + JSON contract)
  tests/
    test_slug.py       Slug ↔ uniqueness behaviour (offline)
    test_parse.py      JSON-draft extraction from messy agent output (offline)
```

---

## How it works (per run)

```
main.py
 └─ data.get_countries()  + data.get_tax_rates()  + data.get_categories()
      (service-role read, bypasses RLS; only is_active countries)
 └─ for each selected country (limited by --limit / POSTS_PER_RUN):
      1. keywords.build_context(country, categories, rates)
           → exact list of allowed countries + this country's real tax_rates
      2. writer.generate_draft(context)
           → openclaw.chat_completion(model="openclaw",
                messages=[system(niche+JSON contract), user(context)])
             The agent (llama3.1) calls web_search to find current
             import-duty/VAT keywords & trends for {country}, then writes a
             blog post grounded in the supplied rates. Returns a JSON block.
           → parse JSON: {title, meta_description, content(markdown),
                          category, image_query, read_time_mins?}
      3. images.fetch_cover(image_query or "{category} {country} import")
           → Unsplash urls.regular  (+ trigger download_location)
      4. publish.insert_draft(...)
           → slug = slugify(title); skip if slug already in blog_posts;
             resolve country_id (by name), category_id (by name/slug);
             read_time_mins = max(1, words/200) if model didn't supply;
             INSERT { ..., is_published:false, published_at:null }
      5. log one-line summary (created / skipped-duplicate / error)
```

### Niche enforcement (the "only the countries in Supabase × tax topics" part)
- **Prompt-injected**: the system prompt hard-codes the exact allowed country
  list (read live from Supabase) and the topic scope (import duty/VAT/excise/
  levy/de-minimis/landed cost). When a country is added to the DB it appears on
  the next run with no code change.
- **DB-grounded figures**: the user prompt includes this country's real
  `tax_rates` rows; the model is instructed to use those numbers verbatim.
- **Post-filter**: `publish` rejects a draft whose resolved country isn't a real
  `countries` row — belt-and-suspenders against off-niche output.

---

## OpenClaw integration detail (`seo_bot/openclaw.py`)

- Talk to the Gateway's OpenAI-compatible endpoint with `requests`:
  `POST {OPENCLAW_GATEWAY_URL}/v1/chat/completions`,
  header `Authorization: Bearer {OPENCLAW_GATEWAY_TOKEN}`,
  body `{ "model": "openclaw", "messages": [...] }`.
  Optional header `x-openclaw-model: ollama/llama3.1:8b` to pin the backend
  (allowed for token-bearer callers per the docs).
- This runs the **full agent path with tools** (so web_search is available),
  unlike `infer model run` which is tool-less. Confirmed in
  `docs/gateway/openai-http-api.md`.
- Robustness: timeout (agent + search is slow — allow ~300s), one retry, clear
  error if the gateway is down or returns 401/429. The model is told to emit a
  single fenced ```json block; `writer` extracts the last JSON object and
  validates required keys, retrying the turn once with a "return valid JSON only"
  nudge if parsing fails (8B models stray).

---

## Environment (`seo-bot/.env`, documented in `.env.example`)

```env
# Supabase — reuse VALUES from client/.env.local (service-role bypasses RLS)
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=

# OpenClaw gateway (from `openclaw gateway` host:port + configured token)
OPENCLAW_GATEWAY_URL=http://127.0.0.1:<port>
OPENCLAW_GATEWAY_TOKEN=
OPENCLAW_MODEL=ollama/llama3.1:8b

# Unsplash (https://unsplash.com/developers → app → Access Key)
UNSPLASH_ACCESS_KEY=

# Run behaviour
POSTS_PER_RUN=3
POST_AUTHOR=DutyBridge
```

`.env` is gitignored. Root `client/.gitignore` already ignores `.env*`; add a
`seo-bot/.gitignore` for the Python artifacts.

---

## Files to create
- All of `seo-bot/**` listed above (new; directory is currently empty).
- `_docs/seo-bot-plan.md` — this plan, written as the project spec (step 0).

## Files to read/reuse (no edits)
- `client/src/lib/supabase/admin.ts` — env-var names + service-role client shape.
- `client/supabase/migrations/20260504083419_initial_schema.sql` — `blog_posts`
  column types & constraints.
- `client/src/lib/data/blog.ts` — the exact field set the site reads back.
- `client/src/app/[lang]/(site)/blog/[slug]/page.tsx` — markdown rendering rules.
- OpenClaw docs under
  `~/.nvm/versions/node/v24.15.0/lib/node_modules/openclaw/docs/`
  (`gateway/openai-http-api.md`, `cli/infer.md`, `tools/duckduckgo-search.md`,
  `providers/ollama.md`).

No changes are made to the `client/` app or the database schema.

---

## Verification (end-to-end)

1. **Prereqs green**: `openclaw infer web search --query "Kenya import duty 2026" --json`
   returns results; `openclaw infer model run --model ollama/llama3.1:8b
   --prompt "Reply: pong" --json` returns `pong`.
2. **Offline unit tests**: `pytest seo-bot/tests` (slugging + JSON parsing,
   no network).
3. **Dry run**: `python seo-bot/main.py --dry-run --country Kenya` — prints the
   assembled draft JSON + chosen Unsplash URL; **no DB write**. Confirm the
   article uses the real Kenya tax_rates numbers and stays on-niche.
4. **Single live insert**: `python seo-bot/main.py --country Kenya --limit 1` —
   inserts one draft. Verify via Supabase (service-role read or dashboard):
   row exists with `is_published = false`, `published_at = null`, valid
   `country_id`, non-empty `content`, and a resolving `cover_image_url`.
5. **Site safety check**: confirm the draft does **not** appear on the public
   blog (RLS hides `is_published = false`). After a manual review/publish toggle
   in the DB, confirm it renders at `/{lang}/blog/{slug}`.
6. **Dedupe**: re-run the same command — the existing slug is skipped (logged
   `skipped-duplicate`), no second row.
