# SEO Bot

A Python bot that writes SEO blog drafts for one or more sites and sends them to
each site's own API as **drafts** for human review. It was built for
DutyPricing (import-tax articles for African markets); everything that is
specific to a site now lives in a folder under `sites/`, so adding a site is
adding a folder — not changing code.

Per keyword, it runs a structured multi-stage pipeline: it builds a keyword
cluster, gathers internal/external links, researches the top-ranking competitor
pages with an **OpenClaw agent** (`web_search` + `web_fetch`), and writes a
voice-matched article grounded in the
site's **own facts** (`sites/<id>/data.json`) — with a TL;DR, a keyword cluster,
and a 6–8 entry FAQ. It pulls a cover image from **Unsplash** and POSTs the
result to the site's API endpoint, which saves it unpublished.

You choose the keywords (for example from Google Keyword Planner and Search
Console) and say what each post is about:

- `--keyword` plus at least one of `--country` / `--provider` (the axes DutyPricing
  uses; see below).
- `--site` picks the site; it is optional while only one exists.

## Sites

Each site is a folder:

```
sites/<id>/site.json      name, intro, voice scope, link layout, API endpoint
sites/<id>/data.json      the site's facts: axes, quotable facts, published posts
sites/<id>/references/    voice, banned words, stories, trusted source links
sites/<id>/keywords.csv   every keyword (primary + secondary) ever used — built by the bot
```

| Piece | What it is | Docs |
| --- | --- | --- |
| `site.json` | Everything about the site's voice and shape: brand name, the writer's intro, topic scope, link patterns, cover-image fallbacks, API URL, and its own terminology for rates/charges/the worked-example formula (`vocab` — see `app/sites.py`'s `Vocab`). Secrets are **not** here. | `app/sites.py` |
| `data.json` | The one uniform way every site gives the bot its facts. Anything not in here is not a fact the bot may state. | [`_docs/site-data.md`](_docs/site-data.md) |
| API endpoint | The one thing a site must build: accept a post, save it as a draft. | [`_docs/site-api.md`](_docs/site-api.md) |
| `keywords.csv` | The site's keyword ledger — checked **before anything else** for every run. Not something you write; the bot appends to it after each confirmed publish. | `app/ledger.py` |

The API token comes from the environment as `<SITE_ID>_API_TOKEN` (for
DutyPricing: `DUTYPRICING_API_TOKEN`); `<SITE_ID>_API_URL` overrides the endpoint
for local testing.

### DutyPricing's three scope axes

DutyPricing's `data.json` has three axes — country, category, provider — and a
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

> The wording around those three axes (countries × categories × rates) is still
> shaped for DutyPricing. Generalising it for a second kind of site is part of
> onboarding that site. Brand, links, API, cover fallbacks and references are
> already per site.

> The original design spec lives in [`_docs/seo-bot-plan.md`](_docs/seo-bot-plan.md);
> the richer-pipeline upgrade is in
> [`_docs/brief-pipeline-upgrade-plan.md`](_docs/brief-pipeline-upgrade-plan.md).

---

## How it works

```
load the site     sites/<id>/site.json  +  sites/<id>/data.json
                  (a warning is printed if data.json is over 30 days old)

per keyword target:
  [0] ledger check   REJECT immediately — no cluster, no research, no model
                      call, nothing sent — if the keyword or any secondary
                      keyword was already used on this site, as EITHER a
                      primary or a secondary keyword of a past post.

Past that gate, the 6-stage pipeline (printed live):
  [1] cluster       build_cluster or custom secondary   → 4-6 phrases
  [2] links         build_links     → 3-5 internal (site pages + its published
                                       posts from data.json) + 2-3 external
                                       (allow-list) — exact URLs, no hallucination
  [3] research      research_serp   → OpenClaw agent: web_search, then
                                       web_fetch the top 1-5 ORGANIC results
                                       (the ranks being targeted) and read them
                                       → {format, word_count, h2_topics,
                                       paa_questions, gap, pages_read}
                                       (deterministic fallback, pages_read=0,
                                       if search/every fetch fails)
  [4] write draft   generate_draft  → the model writes the article: title, meta,
                                       content, tldr, keyword_cluster, faqs[6-8],
                                       grounded in the site's facts + brand voice,
                                       then auto-fixed against quality.evaluate
                                       (facts grounding, keyword in the opening,
                                       banned words, length, link counts) for up
                                       to quality.MAX_FIX_ATTEMPTS extra turns
  [5] cover image   fetch_cover     → Unsplash hero for the draft's image_query
  [6] publish       publish_draft   → validate, fold TL;DR into the body, POST to
                                       the site's API (always a draft)
```

**The draft is graded before it's sent, not just generated.** Once a
structurally valid draft exists, `app/generation/quality.py` runs five checks
that have nothing to do with JSON shape: does the exact title appear in the
article's opening (the prompt already demands this; this is what verifies it
happened); any word from the site's own banned-word list; is the body within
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
draft, not this check.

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
`data.json`, the topic scope from `site.json`) and **post-filtered** before
sending (a draft whose category isn't one the site carries is rejected — unless
the post was never category-scoped, where an empty category is the contract being
met). A draft with no country, category, *and* provider is rejected outright: it
would be filed nowhere. The percentages come from `data.json`, not the model —
research only adds freshness.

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

**Brand voice** comes from `sites/<id>/references/*.md` (voice, banned words, the
"AI tells" checklist, brand facts, a story/opinion bank, and the external-link
allow-list). The loader injects *distilled* rules into the prompt — never whole
files — to respect the model's token budget. Edit those files to tune the voice;
no code change needed. `stats.md` needs two sections, `## About the site` and
`## Key facts`.

**Links** are deterministic: internal URLs are built from the site's link layout
and the posts listed in `data.json` (so they're guaranteed real), external URLs
come only from `references/sources.md`. Anything the model links to that isn't on
the supplied set is stripped before sending. A provider-only post has no country
page to link to, so its related links come from other posts about the same
provider, and its external sources are the `## Global` allow-list entries rather
than one country's revenue authority.

**Drafts only.** The payload has no publish flag and the endpoint must save the
post unpublished, so a bug in the bot can never put a post live. Publishing
happens on the site, after review.

**No keyword is ever written twice, in either role.** `sites/<id>/keywords.csv`
is one flat table — one row per keyword, tagged `primary` or `secondary` — not
a packed list buried inside each primary keyword's row. That shape is what
makes the check both correct and cheap: a new primary keyword is rejected if
it collides with *any* past keyword, whether that keyword was itself used as a
primary or as a secondary, and the same rule applies to a new secondary
keyword. A keyword is only ever marked used once the site's API has confirmed
the post was actually saved — a rejected draft, a failed send, or a dry-run
never blocks a later retry.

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
| `SUPABASE_URL` | *export only* — value of `NEXT_PUBLIC_SUPABASE_URL` in `../client/.env.local` |
| `SUPABASE_SERVICE_ROLE_KEY` | *export only* — value of `SUPABASE_SERVICE_ROLE_KEY` in `../client/.env.local` |
| `OPENCLAW_GATEWAY_URL` | host:port from `openclaw gateway` (e.g. `http://127.0.0.1:18789`) |
| `OPENCLAW_GATEWAY_TOKEN` | the `gateway.auth.token` you set in step 3 |
| `UNSPLASH_ACCESS_KEY` | https://unsplash.com/developers → your app → Access Key |
| `DUTYPRICING_API_TOKEN` | the bearer token DutyPricing's endpoint expects (see [`_docs/site-api.md`](_docs/site-api.md)); `<SITE_ID>_API_TOKEN` for any other site |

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
`sites/<id>/keywords.csv`, the target is rejected with a message naming exactly
what it collided with and whether that was a primary or secondary keyword of a
past post:

```
→ 'Kenya electronics duty' — REJECTED, not generating
  ✗ 'Kenya electronics duty' was already used as a published post's primary keyword on 2026-12-01 (https://dutypricing.com/en/blog/kenya-electronics-duty)
```

The file is append-only and the bot writes it; you don't need to maintain it
by hand, though you can inspect it (it's a plain CSV) to see what's already
been covered for a site.

## Adding a site

1. Create `sites/<id>/site.json` (copy `sites/dutypricing/site.json`; `id` must
   match the folder name).
2. Create `sites/<id>/data.json` — by hand for a site without a database
   ([format](_docs/site-data.md)), or via an exporter for one with a database.
3. Create `sites/<id>/references/` with at least `voice.md` and `sources.md`
   (copy DutyPricing's as a starting point).
4. Build the site's API endpoint ([spec](_docs/site-api.md)) and set
   `<ID>_API_TOKEN` in `.env`.
5. Check it end to end without sending anything:
   `python3 main.py --site <id> --dry-run --keyword "..." --country ...`

## DutyPricing setup

DutyPricing's facts live in Supabase, so `data.json` is generated from it. This
is the only step that needs the Supabase service-role key:

```bash
python3 -m app.export_data --site dutypricing      # writes sites/dutypricing/data.json
```

Run it again whenever rates change or new posts go live (the bot warns when the
file is over 30 days old). DutyPricing's site must also expose the API endpoint
described in [`_docs/site-api.md`](_docs/site-api.md), including the `faqs jsonb`
column on `blog_posts` that it stores each post's FAQ in.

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

# Limit and dry-run (dry-run needs no API token and sends nothing)
python3 main.py --limit 1 --keyword "Kenya electronics duties 2026" --country KE
python3 main.py --dry-run --keyword "Kenya electronics duties 2026" --country KE

# Codes, names, slugs all work interchangeably
python3 main.py --keyword "Nigeria electronics duties 2026" --country Nigeria --category Electronics

# Error — a keyword needs a subject, and a scope flag needs a keyword
python3 main.py --keyword "Kenya electronics duties 2026"  # error (no --country/--provider)
python3 main.py --country KE         # error (no --keyword)
```

The bot sends each post to the site's endpoint, which saves it **unpublished**.
The run prints the post's URL when the endpoint returns one; review it on the
site and publish it there. A `409` from the endpoint (that slug already exists)
is reported as a skip, not an error.

> **Changed in this version:** the Supabase keyword queue (`seo_keywords`, "DB
> mode") and the `--publish` flag are gone. Keywords now come from you on the
> command line, posts always arrive as drafts, and every keyword (primary and
> secondary) is checked against the site's own ledger before anything runs —
> see *Keyword ledger* above.

---

## Tests

Offline unit tests (no network / DB) cover slug generation, read-time, category
resolution, JSON-draft parsing (incl. FAQs / TL;DR / cluster coercion + link
stripping), SERP-research parsing and fallback, the reference loader, the keyword
cluster, link building/validation, the three scope axes (`test_provider.py`),
the LLM provider chain (`test_llm.py`), and the site layer:

- `test_sites.py` — site profile loading and validation, API settings from the environment.
- `test_facts.py` — `data.json` parsing, validation, lookup and freshness.
- `test_export_data.py` — the DutyPricing exporter, including a round trip that
  proves the exported file yields the same rate lines as the old database path.
- `test_publish_api.py` — the wire contract with a site's endpoint: headers, body,
  and how every response code is handled.
- `test_ledger.py` — the keyword ledger: conflict detection across primary and
  secondary keywords, persistence, and malformed-file errors.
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

The dry-run prints the full 6-stage trace plus the draft's title, TL;DR, cluster,
FAQ questions, and link counts.
