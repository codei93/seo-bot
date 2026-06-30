# Plan: Upgrade `seo-bot/` blog pipeline to mirror `brief/`'s richer process

## Context

`brief/` generates blog posts via a Claude Code skill (`brief/.claude/skills/blog/SKILL.md`)
with a structured 10-stage pipeline: pick keyword → build cluster → research top-3 SERP
(format, word-count target, union of H2 topics, mined People-Also-Ask questions) → plan
voice/scope from `references/*.md` (banned words, tone, "AI tells" checklist) → fetch
images → write a rich content object (`tldr`, `keywordCluster[]`, `faqs[]` of 6–8 Q&A) →
create route → update index → mark used → `npm run build`.

`seo-bot/` is a Python pipeline that does **one** agent call and inserts a `blog_posts`
row into Supabase, rendered dynamically by a separate client Next.js app. Its current
flow (`main._generate_for_target`): `build_context → pick_category → generate_draft →
fetch_cover → publish_draft → mark used`. The single agent call
(`app/generation/writer.py`) emits a flat JSON contract `(title, meta_description,
content, category, image_query)`.

**Goal:** port brief's structured, multi-stage quality into seo-bot — explicit SERP
research, keyword cluster, voice/scope reference injection, and structured FAQ output —
**without** replacing seo-bot's two differentiators: (1) niche grounding (real
`tax_rates` injected from the DB), and (2) the DB-draft-insert model. Drop the brief
stages that don't apply (route creation, index update) because the client renders from
the DB.

**Hard constraint shaping every decision:** the model is weak — `llama3.1:8b` /
`deepseek-v4-flash` via the OpenClaw agent (one tool: `web_search`; no WebFetch/file
reads), **not Claude**. Bigger JSON contracts and longer prompts degrade reliability
fast. So: split work into small single-purpose agent calls with tight contracts, inject
*distilled* rules (not whole reference files), and keep deterministic Python assembly
wherever possible.

**User decisions locked:** follow brief's pipeline faithfully; add structured `faqs[]`
end-to-end (incl. DB persistence); port **all** reference files, brand-adapted for
DutyPricing (a product, not a person).

---

## Stage mapping (brief → seo-bot)

| Brief stage | seo-bot translation | Status | File |
|---|---|---|---|
| Pick keyword (CSV) | `get_unused_keyword()` / CLI `--keyword` | KEEP | `app/db.py`, `main.py` |
| Build cluster | `build_cluster()` — deterministic Python (no CSV here) | NEW | `app/generation/research.py` |
| Build link context | `build_links()` — deterministic Python: real internal URLs from DB + curated external allow-list | NEW | `app/generation/links.py` |
| Research top-3 SERP | `research_serp()` — dedicated `web_search` agent call → small JSON | NEW | `app/generation/research.py` |
| Voice & scope from `references/` | `references.py` loader + distilled-rule injection | NEW | `app/generation/references.py`, `references/*.md` |
| Fetch images (hero + per-H2) | `unsplash.fetch_cover()` **hero-only** | KEEP | `app/clients/unsplash.py` |
| Write content object | `generate_draft()` consumes research+cluster+links+refs, richer JSON | MODIFY | `app/generation/writer.py`, `prompts.py` |
| Internal + external links | 3–5 internal (DB-derived) + 2–3 external (allow-listed) in body, validated post-write | NEW | `app/generation/links.py`, `writer.py`, `prompts.py` |
| `faqs[]` (6–8 Q&A) | new contract field → Draft → DB column | NEW (end-to-end) | `models.py`, `writer.py`, `prompts.py`, `publish.py` |
| Create Next.js route | client renders from DB | **REMOVED** | — |
| Update blog index | client renders from DB (`_revalidate` already busts cache) | **REMOVED** | — |
| Mark keyword used | `mark_keyword_is_used()` + `upsert_keyword()` | KEEP | `app/db.py`, `main.py` |
| `npm run build` verify | replaced by `pytest` + `--dry-run` | REPLACED | `tests/`, `main.py` |

**New orchestration in `main._generate_for_target`:**
`build_context → pick_category → build_cluster → build_links → research_serp → generate_draft(research, cluster, links) → fetch_cover → publish_draft → mark used`.

---

## Recommended approach: two agent calls, not one

The weak model can't reliably web-search, synthesize SERP structure, write ~1200 words,
**and** emit a large nested JSON in one turn. Split it:

**Phase A — `research_serp()`** (the only call using `web_search`; small output = high
parse reliability). Contract:
```json
{ "format": "guide|list|tutorial|comparison|news",
  "word_count_target": 1200,
  "h2_topics": ["...", "..."],     // 5-8: union of SERP H2s + 1-2 gap topics
  "paa_questions": ["...", "..."] } // 5-8: mined PAA/FAQ questions → feed faqs[]
```
Degrade gracefully: `format` defaults `"guide"`; `word_count_target` clamps to
[900, 1800]; on total failure return a **deterministic fallback** (template H2s from
country+category, empty PAA) so a flaky search never hard-fails the run.

**Phase B — `generate_draft()`** (no `web_search`; faster, fewer tool-loop failures).
Consumes the research object + cluster + distilled references + real `tax_rates`.

**`build_cluster()`** — pure Python (no agent call, zero parse risk): primary keyword +
templated same-intent variants seeded from country/category/currency (e.g.
`"<category> import duty <country>"`, `"<category> VAT <country>"`,
`"how much is duty on <category> in <country>"`, `"<country> customs <category> 2026"`).
Returns `list[str]` of 4–6; optionally fold in a couple of Phase-A `paa_questions`.

---

## Internal + external links (`app/generation/links.py`)

brief requires **3–5 internal links + 2–3 external authoritative links** per post. seo-bot
has no in-repo routes to link to (the client app renders from the DB), so links are built
**deterministically in Python — no LLM, no crawling** — and handed to the writer as exact
URLs it must use. The model never invents a URL; a post-write validator strips any link
not on the supplied lists, so a hallucinated slug can never ship.

**Site URL conventions (confirmed):** base `https://dutypricing.com/en`, blog index
`/blog`, single post `/blog/{slug}`, country page `/{country-slug}`. All internal hrefs
are built from these — no `[lang]` variant, the canonical site is the `/en` tree.

### Internal links — `build_internal_links(db, country, category) -> list[Link]`
Source every target from data the bot **already holds or can query** (service-role client),
so each URL is guaranteed real:

| Target | Source | URL |
|---|---|---|
| Country page | `country` (already resolved this run) | `https://dutypricing.com/en/{country.slug-or-code}` |
| Calculator / home | static | `https://dutypricing.com/en` |
| Blog index | static | `https://dutypricing.com/en/blog` |
| 1–3 related posts | `SELECT slug, title FROM blog_posts WHERE country_id = :id AND is_published = true AND slug <> :current ORDER BY published_at DESC LIMIT 3` | `https://dutypricing.com/en/blog/{slug}` |

Each `Link` carries `{url, suggested_anchor}` (e.g. anchor = the related post's title, or
"{country} import duty calculator" for the country page). Always yields at least 3 (home +
blog index + country page) even on a fresh DB with no other posts, so the 3–5 minimum is
always satisfiable. New `Link` dataclass in `app/models.py`. **Confirm the country URL
segment** against the client repo (slug vs code) — the one cross-repo fact to pin.

### External links — curated allow-list (no free-form URLs)
A weak model invents dead URLs, so external links come from a curated list, not the model's
memory. Store in a new `references/sources.md`, loaded by `references.py`
(`pick_sources(country) -> list[Link]`). Inject 2–3 relevant to the target country:
- **Country revenue/customs authority** (KRA Kenya, Nigeria Customs/FIRS, GRA Ghana, SARS
  South Africa, URA Uganda, etc.) — keyed by country.
- **Regional/global bodies** (WCO `wcoomd.org`, WTO `wto.org`, UNCTAD, World Bank trade,
  AfCFTA/EAC/ECOWAS where relevant) — country-agnostic fallback.

### Injection + validation
- **Inject** (user prompt): the exact internal URLs + suggested anchors and the 2–3 external
  URLs, instructed as "link to these exact URLs with descriptive anchor text; do not invent
  other links." Markdown `[anchor](url)`; external get `rel="noopener nofollow"` semantics
  documented for the client renderer.
- **Validate** (in `writer._to_draft` or a small `links.validate_links(content, allowed)`):
  parse all markdown links in `content`; **drop any href not in the supplied internal+
  external set** (prevents hallucinated/404 links). Soft target: ≥3 internal + ≥2 external
  present; below that, one retry nudge, then accept (additive, don't bin a good body).

---

## New writer JSON contract

`prompts.REQUIRED_KEYS` extends with `tldr` and `faqs` (hard), plus soft `keyword_cluster`:

| Field | Type | Constraint | Status |
|---|---|---|---|
| `title` | str | == keyword; 50–70 chars | keep |
| `meta_description` | str | 140–160 chars | keep |
| `content` | str | Markdown; within ~20% of `word_count_target`; `##` H2s mirror `h2_topics`; worked landed-cost example; keyword in first paragraph | keep (richer rules) |
| `category` | str | one allowed category | keep |
| `image_query` | str | 2–4 word Unsplash scene | keep |
| `tldr` | str | 2–4 sentence direct answer | NEW |
| `keyword_cluster` | list[str] | 4–6 phrases (model refines the cluster we pass in) | NEW (soft) |
| `faqs` | list[{question, answer}] | 6–8 entries from `paa_questions` | NEW |

**Validation (`writer._to_draft`):**
- Hard-fail → retry/skip: `title, meta_description, content, category, image_query, tldr, faqs`.
- `faqs`: list, each item non-empty `question`+`answer`; <6 triggers a faqs-specific
  retry nudge; on 2nd failure **soft-degrade** to accept ≥`MIN_FAQS` (=3) rather than
  losing a good body.
- `keyword_cluster`: soft — fall back to the Python cluster if missing/malformed.
- `tldr`: on 2nd miss, derive from first 2 sentences of `content`.

**`generate_draft` signature** gains `*, research: ResearchResult, cluster: list[str],
links: LinkContext` (internal + external `Link` lists).

**`models.py`:** extend `Draft` with `tldr: str = ""`, `keyword_cluster: tuple[str,...] = ()`,
`faqs: tuple[dict,...] = ()` (tuples for frozen-dataclass hashability). Add frozen
`ResearchResult(format, word_count_target, h2_topics, paa_questions)`.

**`publish.build_row`:** add `"faqs": [...] or None` (flag-gated, see schema); compose
`content` to prepend `tldr` as a leading `> **TL;DR**` blockquote (renders with no client
change). `keyword_cluster` is **not** persisted (generation-time SEO signal only).

---

## References (`seo-bot/references/`, brand-adapted)

Create, brand-adapted for DutyPricing (a customs-duty calculator, **not a person**):

- **`voice.md`** — plain, authoritative, answer-first, slightly dry. "Words never used" =
  brief's banned list (`unlock, leverage, seamless, world-class, in today's fast-paced
  world, comprehensive, empower, synergy, cutting-edge`) + no exclamation marks / emoji.
  "Tells that it's AI-written" checklist ported verbatim. Headings are statements; real
  numbers only; keyword in first paragraph.
- **`stats.md`** — canonical **brand** facts only (what DutyPricing is; landed-cost
  formula CIF→duty→VAT base→excise→levy→total; glossary: de-minimis, CIF, HS code).
  **No hard-coded rates** — rates come from the DB at runtime; rule: "never invent a
  percentage, only quote the injected DB figures".
- **`stories.md`** — domain-adapted, non-PII anecdote bank (e.g. under-declared parcel
  held at customs; VAT charged on duty-inclusive value; the de-minimis myth). One per
  post, adapt-don't-recite.
- **`opinions.md`** — domain hot-takes backed by a mechanism/number (cheapest freight ≠
  cheapest landed cost; de-minimis lower than people assume). One per post, backed by a
  figure.
- **`humour.md`** — deliberately minimal: dry, no puns, no exclamation marks. Restates
  restraint so the model doesn't over-correct into jokes.
- **`sources.md`** — curated external-link allow-list (NEW; see "Internal + external
  links"). Per-country customs/revenue authorities + global/regional trade bodies (WCO,
  WTO, UNCTAD, World Bank, AfCFTA/EAC/ECOWAS). The ONLY external URLs the bot may emit.

(Skip `used-keywords.md` — the `seo_keywords` DB table already tracks this.)

**Loader `app/generation/references.py`:** read the `.md` files once (`functools.lru_cache`),
offline-testable. Expose **distilled, char-capped accessors** (not raw files):
`banned_words() -> list[str]`, `ai_tells() -> list[str]`, `voice_rules() -> str`,
`brand_facts() -> str`, `pick_story(keyword/category) -> str|None`,
`pick_opinion(keyword/category) -> str|None`,
`pick_sources(country) -> list[Link]` (external allow-list for this country)
(parse by `##` sections; ~600-char cap each).

**Injection into `prompts.py`:**
- `system_prompt` gains stable **rules**: banned words, condensed AI-tells checklist,
  voice/formatting rules, brand facts.
- `user_prompt` gains the **per-article picks**: one chosen story, one chosen opinion,
  the research object (format, target word count, H2 list to mirror, PAA→FAQ questions),
  the cluster, and the **link context** (exact internal URLs + anchors, 2–3 external
  URLs) — plus the existing real `tax_rates` block (unchanged).
- Both take a `refs` handle so tests can inject a fake. Inject distilled strings only.

---

## Stage progress output (live CLI trace)

With two agent calls + several Python stages (some slow — the `web_search` research call
especially), the run should print **which stage it's in**, so a hang or a soft-degrade is
visible instead of buried. Today `main._generate_for_target` prints only the header,
status, and cover note; expand it to a per-stage trace.

**Helper** (in `main.py`): `_stage(n, total, label, detail="")` → prints
`  [n/total] {label:<14} {mark} {detail}` where `mark` is `…` (in progress) or `✓`/`✗`.
Slow stages print twice — once with `…` before the call, once with `✓`/`✗` after — so the
operator sees activity, not a freeze. No new dependency; pure `print`.

**Per-article trace (7 stages):**
```
→ Kenya (Electronics) [Kenya electronics import duty 2026]
  [1/7] cluster        ✓ 5 phrases
  [2/7] links          ✓ 4 internal, 3 external
  [3/7] research       … web_search
  [3/7] research       ✓ guide, 1200w target, 6 H2s, 7 PAA
  [4/7] write draft    … generating
  [4/7] write draft    ✓ 1,180 words, 7 faqs
  [5/7] cover image    ✓ unsplash hero
  [6/7] publish        ✓ created: kenya-electronics-import-duty-2026
  [7/7] mark used      ✓
```

**Surface soft-degrades inline** (the fallbacks the plan already has), so dropped quality
is visible without reading the row:
- `[3/7] research   ✓ (fallback — search empty)` — deterministic research fallback used.
- `[4/7] write draft ✓ 1,180 words, 5 faqs (degraded, min 3)` — accepted < 6 FAQs on retry.
- `[2/7] links      ✓ 3 internal (1 stripped)` — a disallowed link was removed by `validate_links`.
- `[4/7] write draft … retry (invalid JSON)` — the one-retry path / `JSON_RETRY_NUDGE` fired.
- `[5/7] cover image ✓ fallback query` / `✗ no cover` — Unsplash fell back or found nothing.

**Failures** print `✗ {reason}` on the active stage and return 1 (same error semantics as
today — the run continues to the next target). Stages print on **every** run; `--dry-run`
still adds its detailed field dump at the end (unchanged).

---

## DB / schema change (one cross-repo column)

Current `blog_posts` (client `…/migrations/20260504083419_initial_schema.sql`):
`id, country_id, category_id, title, slug, content, meta_description, cover_image_url,
author, read_time_mins, is_featured, is_published, published_at, updated_at`. No `faqs`.

- **Required (cross-repo, client repo):**
  `alter table blog_posts add column faqs jsonb not null default '[]'::jsonb;`
  Shape `[{question, answer}, ...]`.
- **seo-bot side gated by a flag:** add `FAQS_COLUMN_ENABLED` to `config.py` + `.env.example`
  (default `false`). `build_row` writes `faqs` only when true, so the bot doesn't fail
  inserts before the column ships. Sequence: client migration first → flip flag true.
- **Client follow-ups (flagged, out of seo-bot scope):** add `faqs` to `getPostBySlug`
  select (`client/src/lib/data/blog.ts`), regen `database.types.ts`, render an FAQ block +
  `FAQPage` JSON-LD on `client/src/app/[lang]/(site)/blog/[slug]/page.tsx`.
- `tldr` folds into `content`; `keyword_cluster` not persisted → **no other columns**.

---

## Stages explicitly removed (and why)

- **Create route / update index** — client renders every post from the DB; `_revalidate`
  already busts the cache on insert.
- **Per-H2 images** — client renders a single `cover_image_url`; no slot/renderer for
  section images. Keep hero-only.
- **`npm run build`** — no static build; replaced by `pytest` + `--dry-run`.
- **`used-keywords.md`, `on-page-seo.md`/`project_specs.md` runtime reads** — replaced by
  the `seo_keywords` table and the distilled prompt rules (the weak model can't read files).

---

## Tests (offline, no network/DB)

- **`tests/test_parse.py` (extend):** valid full object incl. 6–8 faqs → Draft; missing
  `faqs` → ValueError; `faqs` < `MIN_FAQS` → ValueError; faq item missing `answer` →
  invalid; `keyword_cluster` missing → falls back; `tldr` missing → derived.
- **`tests/test_research.py` (new):** clean parse; bad `format` → `"guide"`;
  word-count clamp; h2/paa length tolerance; total failure → deterministic fallback.
- **`tests/test_references.py` (new):** loader points at fixture dir; `banned_words()`
  correct; char caps respected; `pick_story/opinion` → None when nothing topical.
- **`tests/test_cluster.py` (new):** `build_cluster` length 4–6, contains primary,
  includes country+category tokens.
- **`tests/test_links.py` (new):** `build_internal_links` always yields ≥3 (home + blog
  index + country) with correct `https://dutypricing.com/en/...` URLs; related-post query
  excludes the current slug; `pick_sources` returns the country authority + a global
  fallback; `validate_links` strips a link whose href isn't in the allowed set and keeps
  allowed ones. (Mock the `blog_posts` query; loader points at a fixture `sources.md`.)
- **`tests/test_publish_row.py` (new/extend):** `build_row` includes `faqs` when flag on,
  omits when off; TL;DR blockquote prepended to content.
- **`tests/test_slug.py`** — unchanged.

---

## Verification

```bash
cd /home/cod3i/projects/personal/dutypricing/seo-bot
pytest -q                                          # all offline contract tests green
python3 main.py --dry-run --limit 1                # DB mode, no writes
python3 main.py --dry-run --keyword "Kenya electronics import duty 2026" --country KE
```
Extend the dry-run print in `_generate_for_target` to show: research (`format`,
`word_count_target`, H2 list, PAA count); cluster (4–6, primary present); draft (title ==
keyword; keyword in first paragraph; word count within ~20% of target; H2s mirror
research; TL;DR blockquote at top); faqs (6–8 non-empty Q+A); **links (3–5 internal to
`dutypricing.com/en...`, 2–3 external from the allow-list; every href real, none stripped)**;
no banned words/AI-tells; hero cover resolved. Then one **live** `--limit 1` (no `--publish`) and inspect the
inserted row in Supabase (`faqs` populated after the client migration; `is_published=false`).

---

## File-change summary (under `seo-bot/`)

- **NEW** `app/generation/research.py` — `build_cluster()`, `research_serp()`.
- **NEW** `app/generation/links.py` — `build_internal_links()`, `build_links()` (combines
  internal + external), `validate_links()`.
- **NEW** `app/generation/references.py` — markdown loader + distilled accessors.
- **NEW** `references/voice.md`, `stats.md`, `stories.md`, `opinions.md`, `humour.md`,
  `sources.md`.
- **MODIFY** `app/generation/prompts.py` — extend `REQUIRED_KEYS`; research/cluster/links/
  refs injection; research contract constants + faqs nudge.
- **MODIFY** `app/generation/writer.py` — `generate_draft` new params (incl. `links`);
  `_to_draft` coerces tldr/cluster/faqs + strips disallowed links; helpers `_coerce_faqs`,
  `_derive_tldr`.
- **MODIFY** `app/models.py` — extend `Draft`; add `ResearchResult`, `Link`, `LinkContext`.
- **MODIFY** `app/publish.py` — `build_row` writes `faqs` (flag-gated) + TL;DR blockquote.
- **MODIFY** `main.py` — orchestrate cluster + links + research before write; `_stage()`
  helper + per-stage progress trace with inline soft-degrade annotations; richer dry-run
  print (incl. link list).
- **MODIFY** `config.py` + `.env.example` — add `FAQS_COLUMN_ENABLED`.
- **EXTEND/NEW** tests as above.
- **CROSS-REPO (client):** `faqs` jsonb migration, `getPostBySlug` select, types regen,
  FAQ render + `FAQPage` JSON-LD.
