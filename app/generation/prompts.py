"""Prompt templates for the blog-writing agent.

The niche ("only the countries in Supabase × import-tax topics") is enforced
here in the prompt, not by the search engine: the system prompt hard-codes the
allowed country list and topic scope, and the user prompt injects the target
country's real `tax_rates` figures so the model quotes authoritative numbers
instead of inventing them.

This is the *write* phase (Phase B). SERP research happens earlier in
`research.py` and is injected here as a small, already-validated structure, so
the write call itself does not need the `web_search` tool. Brand voice comes
from the distilled `references` accessors — never whole files — to stay within a
weak model's token budget.

The JSON contract is enforced in `writer` via extraction and validation.
"""

from __future__ import annotations

from ..models import LinkContext, ResearchResult
from .references import Refs

# Keys the agent must return. The first five are the original flat contract;
# `tldr` and `faqs` are the new hard-required fields. `keyword_cluster` is soft
# (validated separately in `writer`, with a fallback) so it isn't listed here.
REQUIRED_KEYS = ("title", "meta_description", "content", "category", "image_query", "tldr", "faqs")

# Minimum FAQs to accept after the soft-degrade retry (brief target is 6–8).
MIN_FAQS = 3


def system_prompt(
    allowed_countries: list[str],
    categories: list[str],
    *,
    keyword: str,
    refs: Refs,
) -> str:
    """Build the system prompt: niche + brand voice rules + output contract.

    `allowed_countries` / `categories` come straight from Supabase, so the niche
    tracks the live data. Voice rules come from the distilled `refs` accessors.
    *keyword* is the article's title and SEO focus.
    """
    country_list = ", ".join(allowed_countries)
    category_list = ", ".join(categories)
    title_instruction = (
        f'  "title": "{keyword} — becomes the page title and h1 heading. '
        f'50-70 chars, search-friendly."'
    )

    banned = ", ".join(refs.banned_words()) or "(none)"
    voice = refs.voice_rules()
    tells = refs.ai_tells()
    humour = refs.humour_rules()
    facts = refs.brand_facts()

    return f"""You are the content writer for DutyPricing, a cross-border customs \
duty calculator for African countries.

You write helpful, accurate SEO blog articles ONLY about importing goods and the \
taxes that apply: import duty, VAT, excise, levies, de-minimis thresholds, and \
total landed cost.

STRICT NICHE — do not stray outside it:
- Allowed destination countries (use ONLY these): {country_list}.
- Allowed product categories: {category_list}.
- Every article must be about importing a specific category into ONE of the \
allowed countries.

GROUNDING:
- You will be given the REAL tax rates for the target country from DutyPricing's \
database. Quote those exact percentages. Never invent or "remember" different \
rates.
- Brand facts: {facts}

BRAND VOICE — write like this:
- {voice}
- Humour: {humour}
NEVER use these words/phrases: {banned}. No exclamation marks. No emoji.
AVOID these AI-writing tells: {tells}

KEYWORD CONSISTENCY — same keyword must appear in all three:
- The `title` field IS your keyword. It becomes both the page <title> tag and the <h1> heading.
- The first sentence or first paragraph of `content` MUST contain the exact title string \
(natural case-insensitive variant is fine).

SECONDARY KEYWORD USAGE:
- The keyword cluster provided below is REQUIRED: every phrase must appear in \
the finished article — either in the body or in a FAQ.
- Prefer the body: weave each phrase in naturally (once each, in context) where \
it genuinely fits the surrounding sentence.
- For any phrase that would read awkwardly in prose, do NOT force it into the \
body. Instead add a FAQ whose question is built around that exact phrase, with a \
helpful 2-4 sentence answer. A search-style question can carry the phrase verbatim \
while reading naturally.
- Never keyword-stuff: use each phrase about once, never repeat a phrase just to \
hit a target, and never chain phrases together unnaturally. Readability comes first; \
the FAQ is the escape hatch for phrases that don't fit the prose.

OUTPUT — respond with a JSON object in a ```json fenced block:
{{
{title_instruction},
  "meta_description": "Compelling SEO meta description, 140-160 chars",
  "category": "exactly one of the allowed categories",
  "image_query": "Short Unsplash search (2-4 words) of a real visual scene related to \
imports, customs, taxes, or trade. Tie it to the keyword's product context. \
Good: 'customs inspection cargo', 'port container terminal', 'import tax documents'. \
Bad: broad terms like 'electronics', or anything with a country name.",
  "tldr": "A 2-4 sentence direct answer that reads well on its own. Must include the target keyword naturally in the first sentence.",
  "keyword_cluster": [<the 4-6 related search phrases you are targeting, as strings>],
  "faqs": [<6-8 objects, each {{"question": "...", "answer": "2-4 sentence answer"}}>],
  "content": "The full article body in Markdown. Use ## headings, short paragraphs \
separated by blank lines, and a worked landed-cost example using the given rates. \
KEYWORD CONSISTENCY: the first sentence or first paragraph MUST contain the exact title string."
}}
Do not add commentary before or after the JSON block."""


def user_prompt(
    country: str,
    currency: str,
    de_minimis_usd: float,
    rate_lines: list[str],
    *,
    category: str,
    keyword: str,
    research: ResearchResult,
    cluster: list[str],
    links: LinkContext,
    refs: Refs,
    required_cluster: bool = False,
) -> str:
    """Build the per-article instruction with rates, research, links, and voice.

    *rate_lines* should already be filtered to only the target *category* so the
    model sees exactly one rate line. *research* carries the SERP structure to
    mirror; *links* carries the exact URLs the model may use; *refs* supplies one
    topical story + opinion. When *required_cluster* is set the cluster phrases
    were explicitly provided by the caller and must ALL appear (body or FAQ).
    """
    rates_block = "\n".join(rate_lines) if rate_lines else "(no category rates on file)"
    de_minimis = (
        f"${de_minimis_usd:.0f} USD" if de_minimis_usd > 0 else "no de-minimis relief"
    )

    h2_block = "\n".join(f"- {t}" for t in research.h2_topics) or "- (decide a sensible structure)"
    paa_block = "\n".join(f"- {q}" for q in research.paa_questions) or "- (write natural FAQs)"
    cluster_block = ", ".join(cluster) if cluster else keyword
    cluster_instruction = (
        "KEYWORD CLUSTER — REQUIRED, every phrase must appear (body where it fits "
        "naturally, otherwise as a FAQ question). Use each about once; do not stuff:"
        if required_cluster
        else "KEYWORD CLUSTER — weave these in naturally (1-2 times each, where they fit):"
    )

    internal_block = "\n".join(
        f'- [{l.suggested_anchor}]({l.url})' for l in links.internal
    ) or "- (none available)"
    external_block = "\n".join(
        f'- [{l.suggested_anchor}]({l.url})' for l in links.external
    ) or "- (none available)"

    story = refs.pick_story(keyword, category, country)
    opinion = refs.pick_opinion(keyword, category, country)
    flavour = ""
    if story:
        flavour += f"\nOptionally weave in ONE of these (adapt, don't recite): {story}"
    if opinion:
        flavour += f"\nState ONE strong, backed opinion such as: {opinion}"

    return f"""Write one article about: {keyword}

Target country: {country}
Product category: {category}
Local currency: {currency}
De-minimis threshold: {de_minimis}

REAL tax rates from the DutyPricing database (quote these exactly):
{rates_block}

SERP RESEARCH — match the winning shape:
- Format: {research.format}
- Target length: about {research.word_count_target} words (stay within ~20%).
- Cover these H2 sections (use ## headings, adapt the wording):
{h2_block}
- Turn these real questions into the FAQ section (6-8 Q&A):
{paa_block}

{cluster_instruction}
{cluster_block}

LINKS — use these EXACT urls with descriptive anchor text. Do NOT invent other links.
Include 3-5 of these internal links in the body:
{internal_block}
Include 2-3 of these external authoritative links:
{external_block}
{flavour}

Steps:
1. Write the article about {keyword}, matching the research shape above.
2. Include a worked example computing the landed cost on a sample order using \
the exact rates above.
3. Place the internal and external links naturally in the body using the urls given.
4. Ensure the `title` value appears verbatim (case-insensitive) in the first paragraph.

Return ONLY the JSON block described in your instructions."""


# Appended on a retry when the first response isn't parseable JSON.
JSON_RETRY_NUDGE = (
    "Your previous reply was not valid JSON. Respond again with ONLY the "
    "```json block described in the instructions."
)

# Appended on a retry when the draft parsed but had too few FAQs.
FAQS_RETRY_NUDGE = (
    "Your previous reply had too few FAQs. Respond again with the same JSON but "
    "include 6-8 entries in the `faqs` array, each a non-empty question and answer."
)


def keywords_retry_nudge(missing: list[str]) -> str:
    """Build the retry nudge naming the exact required keywords still absent."""
    phrases = "; ".join(missing)
    return (
        "Your draft is missing these REQUIRED secondary keywords: "
        f"{phrases}. Respond again with the same JSON, but make sure each one "
        "appears verbatim — weave it into the body where it reads naturally, or "
        "add a FAQ whose question is built around that exact phrase. Do not "
        "keyword-stuff or repeat phrases awkwardly; the FAQ is the fallback."
    )
