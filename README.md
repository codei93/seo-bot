# DutyBridge SEO Bot

A Python bot that writes import-tax blog drafts for DutyBridge.

Each run reads the **live niche** from Supabase — the active `countries` and
their real `tax_rates` (import duty / VAT / excise / levy) — then, per country,
runs an **OpenClaw agent** (`llama3.1:8b` via Ollama, with the `web_search`
tool) to research and write an article grounded in those exact figures. It pulls
a cover image from **Unsplash** and inserts the result into `blog_posts` as a
**draft** (`is_published = false`) for human review before it goes live.

> The full design spec lives in [`../_docs/seo-bot-plan.md`](../_docs/seo-bot-plan.md).

---

## How it works

```
read countries + categories + tax_rates (service-role, bypasses RLS)
  └─ per country:
       build_context  → that country's real rates + allowed categories
       generate_draft → OpenClaw agent: llama3.1 web-searches, writes JSON draft
       fetch_cover    → Unsplash image for the draft's image_query
       publish_draft  → resolve FKs, dedupe by slug, INSERT is_published=false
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

## Usage

```bash
python main.py                    # generate POSTS_PER_RUN drafts
python main.py --limit 1          # just one
python main.py --country Kenya    # a specific country (repeatable)
python main.py --dry-run --country Kenya   # generate + print, never write the DB
```

Drafts land with `is_published = false`, so they do **not** appear on the public
site until someone flips `is_published = true` (and sets `published_at`) in
Supabase.

---

## Tests

Offline unit tests (no network / DB) cover slug generation, read-time,
category resolution, and JSON-draft parsing:

```bash
pytest
```
