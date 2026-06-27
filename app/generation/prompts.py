"""Prompt templates for the blog-writing agent.

The niche ("only the countries in Supabase × import-tax topics") is enforced
here in the prompt, not by the search engine: the system prompt hard-codes the
allowed country list and topic scope, and the user prompt injects the target
country's real `tax_rates` figures so the model quotes authoritative numbers
instead of inventing them.

Designed for capable models (DeepSeek V4 Flash+) that handle structured JSON
output reliably. The JSON contract is enforced in `writer` via extraction and
validation.
"""

from __future__ import annotations

# Keys the agent must return. Shared with `writer` so the contract has one home.
REQUIRED_KEYS = ("title", "meta_description", "content", "category", "image_query")


def system_prompt(allowed_countries: list[str], categories: list[str], *, keyword: str) -> str:
    """Build the system prompt that fixes the niche and output contract.

    `allowed_countries` / `categories` come straight from Supabase, so the niche
    tracks the live data. *keyword* is the article's title and SEO focus.
    """
    country_list = ", ".join(allowed_countries)
    category_list = ", ".join(categories)
    title_instruction = (
        f'  "title": "{keyword} — becomes the page title and h1 heading. '
        f'50-70 chars, search-friendly."'
    )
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
- Search the web for current context and recent rate changes — but the \
percentages you state must match the database figures you are given.

KEYWORD CONSISTENCY — same keyword must appear in all three:
- The `title` field IS your keyword. It becomes both the page <title> tag and the <h1> heading.
- The first sentence or first paragraph of `content` MUST contain the exact title string \
(natural case-insensitive variant is fine).

OUTPUT — respond with a JSON object in a ```json fenced block:
{{
{title_instruction},
  "meta_description": "Compelling SEO meta description, 140-160 chars",
  "category": "exactly one of the allowed categories",
  "image_query": "Short Unsplash search (2-4 words) of a real visual scene related to \
imports, customs, taxes, or trade. Tie it to the keyword's product context. \
Good: 'customs inspection cargo', 'port container terminal', 'import tax documents', \
'customs declaration desk', 'cargo ship unloading', 'port customs clearance'. \
Bad: broad terms like 'electronics', vague scenes like 'warehouse shelves', \
or anything with a country name.",
  "content": "The full article body in Markdown. 1000-1500 words. Use ## headings, \
short paragraphs separated by blank lines, and a worked landed-cost example \
using the given rates. KEYWORD CONSISTENCY: the first sentence or first paragraph \
MUST contain the exact title string (or natural case-insensitive variant)."
}}
Do not add commentary before or after the JSON block."""


def user_prompt(country: str, currency: str, de_minimis_usd: float, rate_lines: list[str], *, category: str, keyword: str) -> str:
    """Build the per-article instruction with the target country's real rates.

    *rate_lines* should already be filtered to only the target *category* so
    the model sees exactly one rate line. *keyword* is the article's title
    and SEO focus.
    """
    rates_block = "\n".join(rate_lines) if rate_lines else "(no category rates on file)"
    de_minimis = (
        f"${de_minimis_usd:.0f} USD" if de_minimis_usd > 0 else "no de-minimis relief"
    )
    topic = keyword
    return f"""Write one article about: {topic}

Target country: {country}
Product category: {category}
Local currency: {currency}
De-minimis threshold: {de_minimis}

REAL tax rates from the DutyPricing database (quote these exactly):
{rates_block}

Steps:
1. Search the web for current context and recent changes about \
importing {category} into {country}.
2. Write the article about {topic}.
3. Include a worked example computing the landed cost on a sample order using \
the exact rates above.
4. Ensure keyword consistency: the `title` value must appear verbatim (case-insensitive) \
in the first sentence or first paragraph of `content`.

Return ONLY the JSON block described in your instructions."""


# Appended on a retry when the first response isn't parseable JSON.
# Kept simple — capable models rarely need this nudge.
JSON_RETRY_NUDGE = (
    "Your previous reply was not valid JSON. Respond again with ONLY the "
    "```json block described in the instructions."
)
