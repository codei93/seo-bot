# SEO Bot

A Python bot that writes SEO blog posts for one or more sites and sends them to
each site's own API as **drafts by default** for human review, or as published
posts with an explicit `--publish`. It was built for
DutyPricing (import-tax articles for African markets); everything specific to
a site is a row in the bot's own database, so adding a site is adding rows —
not changing code.

Per keyword, it runs a structured multi-stage pipeline: it builds a keyword
cluster, gathers internal/external links, researches the top-ranking competitor
pages with an **OpenClaw agent** (`web_search` + `web_fetch`), and writes a
voice-matched article grounded in the
site's **own facts** (its facts file — see *Sites* below) — with a TL;DR, a
keyword cluster, and a 6–8 entry FAQ. It pulls a cover image from **Unsplash**
and POSTs the result to the site's API endpoint, which saves it unpublished by
default. Pass `--publish` to submit the generated posts as published instead.

You choose the keywords (for example from Google Keyword Planner and Search
Console) and say what each post is about:

- `--keyword` plus at least one of `--country` / `--provider` (the axes DutyPricing
  uses; see below).
- `--site` picks the site; it is optional while only one exists.

## Sites

Each site is three things in **the bot's own database** (`app/store.py` —
MySQL in production, see *The bot's own database* below) plus two files it
points at:

| Piece | What it is | Docs |
| --- | --- | --- |
| a `sites` row | Everything about the site's voice and shape: brand name, the writer's intro, topic scope, link patterns, cover-image fallbacks, API URL and its bearer token (`api_token`), and its own terminology for rates/charges/the worked-example formula (`vocab` — see `app/sites.py`'s `Vocab`). Keep database dumps/access private because the token lives on this row. Points at the two files below by path or URL. | `app/sites.py` |
| its facts file (`about_file_path`) | The one uniform way every site gives the bot its facts. Anything not in here is not a fact the bot may state. A local path or an http(s) URL — prepared/uploaded manually or generated externally. | `context/architecture.md` |
| `site_references` rows | One row per voice/sources/stories/opinions/humour/stats file, each pointing at a manually prepared `.md` (path or URL). | `app/generation/references.py` |
| API endpoint | The one thing a site must build: accept a post, save it as a draft. | `context/architecture.md` |
| the `keywords` table | The site's keyword ledger — checked **before anything else** for every run. Not something you write by hand; the bot inserts into it after each confirmed publish. | `app/ledger.py` |

The API token is stored on the site's own row as `sites.api_token`;
`<SLUG>_API_URL` still overrides the endpoint for local testing.

### DutyPricing's three scope axes

DutyPricing's facts file has three axes — country, category, provider — and a
post can be scoped by any combination:

| Scope | Example | Grounding |
| --- | --- | --- |
| country (+ category) | "Electronics import duty in Kenya" | that country's real rates (from `data.json` facts) |
| provider only | "Does AliExpress charge import duty?" | the landed-cost **formula**, no percentages |
| provider + country | "AliExpress electronics duty in Kenya" | that country's real rates |

The middle row is the important one. A duty percentage is only authoritative for
one jurisdiction, so a post that spans countries is given **no** figures and the
prompt explicitly forbids stating any (including "typical" or "around X%"). It
explains the landed-cost formula and sends the reader to the calculator instead.
Its worked example uses clearly-labelled hypothetical rates.

> This country/category/provider axis model is intentionally DutyPricing-shaped
> and not meant to be generalised further — it will only ever be used for
> tax/duty-style sites. What *is* per site, and lives entirely in the database
> row rather than in code, is everything about a site's own voice: brand,
> links, API, cover fallbacks, terminology (`vocab`), and references.

### A second site, onboarded with zero code changes

`uploads/cleartariff/` is a real second site (not a test fixture) proving the
above: a U.S. import-tariff estimator where `country` means *country of
origin* rather than destination, charges that are `duty`/`MPF`/`HMF` — no VAT
at all — a hand-maintained facts file (no exporter), and its own URL layout,
voice, and reference content, written independently of DutyPricing's. See
`tests/test_second_site.py` for the end-to-end proof, seeded from these real
files.

Onboarding it surfaced three spots that were still hardcoded to DutyPricing's
words despite the `vocab` work above: the deterministic keyword-cluster
templates (`build_cluster`) and the research subject line (`_subject_line`)
both said literal "VAT" and "de minimis"; the FAQ-backfill fallback
(`backfill_faqs`) said "duty, VAT and any levies" and assumed "most African
countries" for a country-less post. All three now read `vocab.rate_noun`,
`vocab.threshold_label`, and `vocab.charge_names`, and the fallback-destination
wording is now geography-neutral ("most destination countries"). **This
changes DutyPricing's own generated cluster/FAQ wording too** (e.g. "Electronics
VAT Kenya" → "Electronics tax rates Kenya") — a direct improvement, since "VAT"
was never an accurate stand-in for duty/VAT/excise/levy as a group, but worth
knowing about if anything downstream expected the old literal wording.

---

## How it works

```
load the site     its `sites` row  +  its facts file (about_file_path)
                  (a warning is printed if the facts file is over 30 days old)

per keyword target:
  [0] ledger check   REJECT immediately — no cluster, no research, no model
                      call, nothing sent — if the keyword or any secondary
                      keyword was already used on this site, as EITHER a
                      primary or a secondary keyword of a past post.

Past that gate, the 6-stage pipeline (printed live):
  [1] cluster       build_cluster or custom secondary   → 4-6 phrases
  [2] links         build_links     → 3-5 internal (site pages + its published
                                       posts from the facts file) + 2-3 external
                                       (allow-list) — exact URLs, no hallucination
  [3] research      research_serp   → OpenClaw agent: web_search, then
                                       web_fetch the top 1-5 ORGANIC results
                                       (the ranks being targeted) and read them
                                       → {format, word_count, h2_topics,
                                       paa_questions, gap, pages_read}
                                       (deterministic fallback, pages_read=0,
                                       if search/every fetch fails)
  [4] write draft   generate_draft  → the model writes the article with the
                                       target keyword required in all four
                                       placements: a distinct editorial title
                                       (or the exact `--title` when supplied),
                                       a 120-155 char meta description
                                       (front-loaded within ~110 chars), the
                                       tldr Quick answer first paragraph, and
                                       the first heading; plus content,
                                       keyword_cluster, faqs[6-8], grounded in
                                       the site's facts + brand voice, then
                                       auto-fixed against quality.evaluate
                                       (facts grounding, Quick answer keyword,
                                       meta length/front-loading, banned words,
                                       length, link counts) for up to
                                       quality.MAX_FIX_ATTEMPTS extra turns.
                                       Broken keyword placements retry with one
                                       targeted nudge naming every issue and
                                       fail that keyword after 3 attempts
  [5] cover image   fetch_cover     → Unsplash hero for the draft's image_query
  [6] publish       publish_draft   → validate, fold TL;DR into the body, POST to
                                       the site's API (draft by default;
                                       `--publish` sends is_published: true)
```

**The draft is graded before it's sent, not just generated.** Once a
structurally valid draft exists, `app/generation/quality.py` runs checks that
have nothing to do with JSON shape: does the target keyword appear in the
leading Quick answer (the prompt already demands this; this verifies it
happened); is the meta description within roughly 120-155 characters and is
the keyword front-loaded within the first ~110 characters for mobile snippets;
any word from the site's own banned-word list; is the body within
80%-150% of the researched target length (a floor tighter than the ceiling,
since thin is the bigger ranking risk); enough internal/external links;
and — only when real rates were supplied — does any sentence mentioning a
charge name (`site.vocab.charge_names`) state a percentage that isn't one of
them, which would be an invented figure. Any issue found gets fed back to the
model as one more turn in the same conversation, asking it to rewrite and fix
it; a draft still has up to `quality.MAX_FIX_ATTEMPTS` (2) goes at this. A
clean draft costs nothing extra — the checks only ever add calls when
something is actually wrong. Nothing here blocks the run: a draft that's still
imperfect after its fix attempts is still sent, with what's wrong listed in the
trace, because the review step before publishing is a human reading the
draft, not this check. Keyword placement is separate and hard: the exact
target keyword (case-insensitive contiguous phrase) must appear naturally in
the `title` (a distinct editorial headline, not just the keyword), the
`meta_description`, the `tldr` Quick answer first paragraph, and the first
heading of the post (the first Markdown heading in `content`, or the title
when content has no heading). The writer retries with one targeted nudge
listing every broken placement and fails the keyword after 3 attempts rather
than publishing an off-contract draft. When publishing, the TL;DR is folded
into `> **Quick answer:** ...` and the target keyword — not the title — is used
as the deterministic fallback if the model omitted it.

**Research reads real competitor pages, not just snippets.** The agent is told
to open the top 1-5 organic results with `web_fetch` and report back two
things: the common ground (so the article doesn't skip what every competitor
covers) and the *gap* — something several of them get wrong, skip, or explain
worse than this site's own data can. That gap becomes 1-2 extra H2 sections
plus an explicit instruction to the writer ("COMPETITIVE EDGE: ..."). If
search or every fetch fails, `pages_read` is 0 and the stage falls back to the
same deterministic template as before — the run is never blocked on it, but
the trace line makes a degraded (no-competitor-data) run visible.

The niche is enforced in the **prompt** (allowed countries/categories come from
the facts file, the topic scope from the site's own row) and **post-filtered**
before sending (a draft whose category isn't one the site carries is rejected —
unless the post was never category-scoped, where an empty category is the
contract being met). A draft with no country, category, *and* provider is
rejected outright: it would be filed nowhere. The percentages come from the
facts file, not the model — research only adds freshness.

Every stage takes the scope axes as optional, and the prompts are assembled from
only the axes that are set. A missing axis is *omitted* rather than sent as an
empty field: a bare `Target country:` line reads to a weak model as a blank to
fill in, and it will invent one.

**Two model calls, not one:** research (with `web_search`) and writing are split
so each has a small, reliable JSON contract — important for weaker models.
Non-critical fields soft-degrade rather than failing the run (a short keyword
cluster falls back to the Python one, a missing TL;DR is derived from the body,
FAQs accept ≥3 on the retry pass), and every fallback is surfaced in the progress
trace.

**Brand voice** comes from the site's `site_references` rows (voice, banned
words, the "AI tells" checklist, brand facts, a story/opinion bank, and the
external-link allow-list — each a manually prepared `.md` file, local or
remote). The loader injects *distilled* rules into the prompt — never whole
files — to respect the model's token budget. Edit a file (and re-seed, or edit
its row, if the path changed) to tune the voice; no code change needed.
`stats.md` needs two sections, `## About the site` and `## Key facts`.

**Links** are deterministic: internal URLs are built from the site's link layout
and the posts listed in its facts file (so they're guaranteed real), external
URLs come only from its `sources` reference file. Anything the model links to
that isn't on the supplied set is stripped before sending. A provider-only post
has no country page to link to, so its related links come from other posts
about the same provider, and its external sources are the `## Global`
allow-list entries rather than one country's revenue authority.

**Drafts by default.** The payload omits any publish flag unless `--publish` is
explicitly passed; supporting endpoints must save omitted/`false` as an
unpublished draft. With `--publish`, the payload includes `"is_published": true`
and DutyPricing publishes immediately with a server-generated timestamp. This
bypasses human review, so use it only when that is intended.

**No keyword is ever written twice, in either role.** The `keywords` table
(in the bot's own database) is one flat table — one row per keyword, tagged
`primary` or `secondary` and linked to its post by a real foreign key — not a
packed list buried inside each primary keyword's row. That shape is what makes
the check both correct and cheap: a new primary keyword is rejected if it
collides with *any* past keyword, whether that keyword was itself used as a
primary or as a secondary, and the same rule applies to a new secondary
keyword. A unique constraint on the same column also means two runs racing on
the same keyword fail safely at the database rather than silently
double-writing it. A keyword is only ever marked used once the site's API has
confirmed the post was actually saved — a rejected draft, a failed send, or a
dry-run never blocks a later retry.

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

### 2. Point OpenClaw at local Ollama + a web search provider

`llama3.1:8b` must be pulled (`ollama pull llama3.1:8b`). Then:

```bash
openclaw onboard --non-interactive --auth-choice ollama --accept-risk
openclaw configure --section web
```

Ensure the default agent is allowed to use **both** `web_search` and
`web_fetch` (config `tools.allow`: `group:web`, or `web_search` and
`web_fetch` individually) and that its model resolves to
`ollama/llama3.1:8b`. `web_fetch` is what the research stage uses to actually
open each competitor page (see *How it works*) — without it allowed, OpenClaw
can still search but the agent can't read a page's real content, and research
degrades to snippet-only guessing.

**Choosing a search provider:** OpenClaw's `web_search` needs one configured
([docs](https://docs.openclaw.ai/tools/web)). As of this writing:

- **SearXNG** — self-hosted, open-source, no API key and no per-query cost at
  all; the genuinely free option if you're willing to run an instance (a small
  box is enough — DigitalOcean works fine). This is what OpenClaw used in the
  original DutyPricing setup and it has run reliably.
- **Tavily** — a hosted API with a free tier (1,000 searches/month, no card),
  no hosting required; a reasonable zero-infra fallback.
- **Brave Search API** — used to have a generous no-card free tier, but as of
  February 2026 new signups get $5/month in credit instead (about 1,000
  queries), and a card is required to sign up; still cheap, just no longer
  free-free.

Any of these work with the research prompt as written — it only needs
`web_search` + `web_fetch` to exist as tools, not a specific provider.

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
| `DATABASE_URL` | the bot's own database — see *The bot's own database* below |
| `OPENCLAW_GATEWAY_URL` | host:port from `openclaw gateway` (e.g. `http://127.0.0.1:18789`) |
| `OPENCLAW_GATEWAY_TOKEN` | the `gateway.auth.token` you set in step 3 |
| `UNSPLASH_ACCESS_KEY` | https://unsplash.com/developers → your app → Access Key |

---

## Agent context and skills (optional)

This repo includes contributor tooling for AI coding agents:

- `AGENTS.md` — required reading order and non-negotiable project rules.
- `context/` — architecture, code standards, library-specific patterns, build
  plan, and progress tracker.
- `.agents/skills/` and `skills-lock.json` — project-local skills for SEO
  auditing and AI SEO, LLM evaluation, Python testing, API security review, and
  prompt-injection testing.

The committed skills are usable as-is. To restore them after removing
`.agents/skills/` or to verify the lockfile:

```bash
npx skills install
npx skills list
```

These are optional contributor tools; the bot and its tests do not depend on
Node, npx, or any installed skill.

---

## The bot's own database

Sites, their reference-file locations, and the keyword ledger live in the
bot's **own** database (`app/store.py`) — never a target site's. Production
uses MySQL via SQLAlchemy; tests use in-memory SQLite (same schema, same
queries — see that file's docstring for the one difference that's handled
automatically: SQLite needs `PRAGMA foreign_keys=ON` per connection, which
MySQL/InnoDB enforces natively).

Three tables:

| Table | Holds | Written by |
| --- | --- | --- |
| `sites` | One row per site — the same fields `site.json` used to hold (name, intro, links, vocab, api_url, `api_token`, `about_file_path`). | An operator / `app/seed_site.py` / a future admin panel |
| `site_references` | One row per (site, reference kind) — `file_path` is a local path or an http(s) URL. | Same as above |
| `keywords` | Every keyword ever used per site, linked to its post by a real foreign key. | The bot itself, via `app/ledger.py` |

```bash
createdb seo_bot   # or: CREATE DATABASE seo_bot; on MySQL
# DATABASE_URL=mysql+pymysql://user:password@localhost/seo_bot
```

The bot creates the tables itself on first use (`store.ensure_schema`, a plain
`CREATE TABLE IF NOT EXISTS` — safe to call on every run) — no separate
migration step. It has full read/write rights on all three tables; there's no
reduced-permission mode, since it's the bot's own database.

**Seeding a site from files:** `uploads/dutypricing/{site.json,references/}` and
the generated facts snapshot `uploads/dutypricing/data.json` are kept in this
repo as version-controlled, reviewable sources for DutyPricing's own config
and facts (not read by the bot directly anymore). Load them into the database
with:

```bash
python3 -m app.seed_site --config uploads/dutypricing/site.json \
    --references-dir uploads/dutypricing/references \
    --about-file-path uploads/dutypricing/data.json
```

Re-running it after an edit updates the existing row rather than duplicating
it. Because the database stores those file locations, re-run `seed_site` with
the new paths (or update `sites.about_file_path` and
`site_references.file_path` directly) after renaming or moving a site folder —
for example from the old `sites` folder to `uploads` — so existing rows do not
keep pointing at the old location. An admin panel (or hand-written SQL) can
populate `sites` and `site_references` directly instead — `seed_site.py` is a
convenience, not the only way in.

The tracked `uploads/dutypricing/data.json` snapshot should be refreshed from
DutyPricing's external facts source and committed whenever rates change or new
posts go live; the site's `about_file_path` points at that file.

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

## Keyword ledger

Nothing is generated or sent until the keyword gate passes. If `--keyword
"Kenya electronics duty"` (or any of its `--secondary-keywords`) is already in
the `keywords` table for this site, the target is rejected with a message
naming exactly what it collided with and whether that was a primary or
secondary keyword of a past post:

```
→ 'Kenya electronics duty' — REJECTED, not generating
  ✗ 'Kenya electronics duty' was already used as a published post's primary keyword on 2026-12-01 (https://dutypricing.com/en/blog/kenya-electronics-duty)
```

You don't maintain this table by hand — the bot inserts into it after each
confirmed publish — though you can query it directly (plain SQL) to see what's
already been covered for a site.

## Adding a site

1. Add a `sites` row and its `site_references` rows — either with
   [`app/seed_site.py`](#the-bots-own-database) from a `site.json`-shaped file
   plus a references folder (use `uploads/dutypricing/site.json` and
   `references/` as a starting point, but provide the new site's own facts file
   rather than reusing DutyPricing's `data.json`), or directly (an admin panel,
   hand-written SQL).
2. Give it a facts file — prepared or generated externally — and point
   `about_file_path` at it (local path or URL). The expected schema and draft
   API contract are summarized in `context/architecture.md`.
3. Build the site's API endpoint and set `api_token` on the site's row (e.g.
   `seed_site --api-token`, direct SQL, or an admin panel).
4. Check it end to end without sending anything:
   `python3 main.py --site <slug> --dry-run --keyword "..." --country ...`

## DutyPricing setup

DutyPricing's facts file is generated/maintained outside this bot. A tracked
snapshot lives at `uploads/dutypricing/data.json` and is pointed to by the site's
`about_file_path`; refresh and commit it whenever rates change or new posts go
live (the bot warns when the file is over 30 days old). DutyPricing's site must
also expose the blog-post API endpoint described in `context/architecture.md`,
including the `faqs jsonb` column on `blog_posts` that it stores each post's FAQ
in.

---

## Usage

```bash
# --keyword plus --country and/or --provider (--site is optional while there is one site)
python3 main.py --keyword "Kenya electronics duties 2026" --country KE
python3 main.py --keyword "Kenya electronics duties 2026" --country KE --category electronics
python3 main.py --keyword "Kenya electronics duties 2026" --country KE --keyword "Nigeria electronics duties 2026" --country NG

# Pick the site explicitly
python3 main.py --site dutypricing --keyword "Kenya electronics duties 2026" --country KE

# Provider-only — applies to every market, no percentages quoted
python3 main.py --keyword "Does AliExpress charge import duty" --provider AliExpress

# Provider + country — a marketplace post grounded in one country's real rates
python3 main.py --keyword "AliExpress electronics duty in Kenya" --provider AliExpress --country KE --category electronics

# With custom secondary keywords (comma-separated)
python3 main.py --keyword "Electronics import duty in South Africa" --country ZA --category electronics --secondary-keywords "electronics VAT ZA,how much is duty on electronics in ZA,ZA customs electronics"

# With a supplied exact editorial title (optional, repeatable, aligned by position with --keyword)
python3 main.py --keyword "Kenya electronics duties 2026" --country KE \
  --title "Kenya Electronics Duties 2026: Complete Import Guide"

# Submit immediately as published instead of draft (applies to every post in the run)
python3 main.py --publish --keyword "Kenya electronics duties 2026" --country KE

# Limit and dry-run (dry-run needs no API token and sends nothing)
python3 main.py --limit 1 --keyword "Kenya electronics duties 2026" --country KE
python3 main.py --dry-run --keyword "Kenya electronics duties 2026" --country KE

# Codes, names, slugs all work interchangeably
python3 main.py --keyword "Nigeria electronics duties 2026" --country Nigeria --category Electronics

# Error — a keyword needs a subject, and a scope flag needs a keyword
python3 main.py --keyword "Kenya electronics duties 2026"  # error (no --country/--provider)
python3 main.py --country KE         # error (no --keyword)
```

`--title` is optional. When supplied, that exact title is used for the post
(and its slug) instead of an LLM-generated headline; it must contain the
primary keyword verbatim and must not be just the keyword itself. Titles are
positionally aligned with `--keyword` without reuse: keywords past the last
supplied title use an LLM-generated title, and more titles than keywords is an
error.

By default the bot sends each post to the site's endpoint, which saves it
**unpublished**. Pass `--publish` to send `"is_published": true` on every live
post in the run; supporting endpoints publish it immediately. The run prints
the post's URL when the endpoint returns one. A `409` from the endpoint (that
slug already exists) is reported as a skip, not an error, and does not upgrade
an existing draft to published.

> **Changed in this version:** the old keyword queue (`seo_keywords`, "DB
> mode") is gone. Keywords now come from you on the command line, posts default
> to drafts (with `--publish` available as an explicit override), and every
> keyword (primary and secondary) is checked against the site's own ledger
> before anything runs — see *Keyword ledger* above.

---

## Tests

Offline unit tests cover slug generation, read-time, category resolution,
JSON-draft parsing (incl. FAQs / TL;DR / cluster coercion + link stripping),
SERP-research parsing and fallback, the reference loader, the keyword cluster,
link building/validation, the three scope axes (`test_provider.py`), the LLM
provider chain (`test_llm.py`), and the database-backed site layer — all
against **in-memory SQLite** (via `app/store.py`), never a real MySQL server or
network call:

- `test_store.py` — the schema and CRUD helpers themselves: idempotent
  `ensure_schema`, JSON column round-trips, and `ON DELETE CASCADE` from a site
  to both its references and its keywords.
- `test_sites.py` — site profile loading and validation from a `sites` row,
  API settings from the environment.
- `test_seed_site.py` — loading a `site.json`-shaped file (+ references folder)
  into the database, including the real committed DutyPricing files.
- `test_facts.py` — facts-file parsing, validation, lookup and freshness, local
  and remote (`about_file_path` as a path or an http(s) URL).
- `test_publish_api.py` — the wire contract with a site's endpoint: headers, body,
  and how every response code is handled.
- `test_ledger.py` — the keyword ledger: conflict detection across primary and
  secondary keywords, cross-site isolation, the unique constraint catching a
  write race, and cascading deletes.
- `test_second_site.py` — onboards the real `uploads/cleartariff/` files (not a
  synthetic fixture) and runs the full pipeline against them: its own vocab,
  URL layout, and voice show up with zero DutyPricing leakage; two real sites
  coexist in one database with isolated keyword ledgers; the provider axis
  works with ClearTariff's own provider list.
- `test_quality.py` — each quality check in isolation, plus `evaluate` end to
  end on a clean and a multi-issue draft.
- `test_writer_quality.py` — the auto-fix loop inside `generate_draft`: a clean
  draft costs exactly one model call, a fixable issue costs one more and comes
  back clean, an unfixable one still returns (never raises) after the fix
  budget, and a fix-round reply that fails to parse keeps the last good draft.
- `test_main_flow.py` — the whole pipeline for a second, made-up site (proving
  nothing is hardwired to DutyPricing), plus the ledger gate end to end: a
  reused keyword is rejected before any model call, a successful publish is
  recorded and blocks an immediate retry, and a failed or dry-run attempt
  never blocks one; a successful competitor-research result reaching the
  writer's prompt with `pages_read` visible in the trace; and the quality
  trace itself — issues reported for a thin draft, "quality checks clean" and
  no extra model calls for a clean one.

```bash
pytest
```

For an end-to-end check without sending anything:

```bash
python3 main.py --dry-run --keyword "Kenya electronics import duty 2026" --country KE
```

The dry-run prints the full 6-stage trace plus the intended status
(`draft`/`published`), title, TL;DR, cluster, FAQ questions, and link counts.
