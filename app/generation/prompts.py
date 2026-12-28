"""Prompt templates for the blog-writing agent.

The niche ("only the countries in the site's facts file × import-tax topics") is enforced
here in the prompt, not by the search engine: the system prompt hard-codes the
allowed country list and topic scope, and the user prompt injects the target
country's real `tax_rates` figures so the model quotes authoritative numbers
instead of inventing them.

An article is scoped by up to three optional axes — country, category, and
provider (marketplace) — so both prompts are assembled from only the axes that
are set. Two rules matter more than they look:

1. A missing axis is *omitted*, never emitted as an empty field. "Target
   country: " with nothing after it reads to a weak model as a blank to fill in,
   and it invents one.
2. With no target country, no percentages are supplied and the model is
   explicitly forbidden from stating any — a rate is only authoritative for one
   jurisdiction, so a cross-country post that quoted one would be wrong
   everywhere else. Such posts are grounded in the landed-cost formula instead.

This is the *write* phase (Phase B). SERP research happens earlier in
`research.py` and is injected here as a small, already-validated structure, so
the write call itself does not need the `web_search` tool. Brand voice comes
from the distilled `references` accessors — never whole files — to stay within a
weak model's token budget.

The JSON contract is enforced in `writer` via extraction and validation.
"""

from __future__ import annotations

import json

from ..models import ArticleContext, LinkContext, ResearchResult
from ..sites import Site
from .references import Refs

# Keys the agent must return. The first five are the original flat contract;
# `tldr` and `faqs` are the new hard-required fields. `keyword_cluster` is soft
# (validated separately in `writer`, with a fallback) so it isn't listed here.
# `category` is required only on a category-scoped post — see `writer._to_draft`.
def _emphasize_last(phrase: str) -> str:
    """Upper-case only the last word of *phrase* (``"landed-cost formula"`` ->
    ``"landed-cost FORMULA"``), the house style for stressing one word in prose."""
    parts = phrase.rsplit(" ", 1)
    return phrase.upper() if len(parts) == 1 else f"{parts[0]} {parts[1].upper()}"


REQUIRED_KEYS = ("title", "meta_description", "content", "category", "image_query", "tldr", "faqs")

# Minimum FAQs to accept after the soft-degrade retry (brief target is 6–8).
MIN_FAQS = 3


def system_prompt(
    allowed_countries: list[str],
    categories: list[str],
    *,
    keyword: str,
    refs: Refs,
    site: Site,
    provider: str = "",
    country_scoped: bool = True,
    category_scoped: bool = True,
    forced_title: str | None = None,
) -> str:
    """Build the system prompt: niche + brand voice rules + output contract.

    `allowed_countries` / `categories` come from the site's `data.json`, so the
    niche tracks its data. *site* supplies the brand intro, topic scope and the
    name of its tool. Voice rules come from the distilled `refs` accessors.
    *keyword* is the article's search target; it must appear inside the
    editorial `title` (which must be distinct from the keyword itself) and in
    the article's opening.

    The niche block adapts to the article's scope, because the old wording ("every
    article must be about importing a specific category into ONE of the allowed
    countries") actively fights a provider post:

    - *provider* names the marketplace the post is about, when there is one.
    - *country_scoped* False → the post applies to every country; the model is
      told not to single one out, and no rates are quoted.
    - *category_scoped* False → the post applies across categories.
    """
    country_list = ", ".join(allowed_countries)
    category_list = ", ".join(categories)
    if forced_title:
        title_instruction = (
            f'  "title": {json.dumps(forced_title)} (use this EXACT supplied title '
            "unchanged; it becomes the page title and h1 heading)"
        )
        title_consistency_rule = (
            f"- The `title` field is FIXED to the supplied title "
            f"{forced_title!r}. Copy it exactly; do not rewrite it."
        )
        title_content_rule = (
            "the title is the supplied fixed editorial headline containing the "
            "target keyword"
        )
    else:
        title_instruction = (
            f'  "title": "A distinct, search-friendly editorial headline (50-70 chars) '
            f'that contains the target keyword ({keyword}) verbatim and is not just '
            f'the keyword itself. Becomes the page title and h1 heading."'
        )
        title_consistency_rule = (
            "- The `title` field MUST be a distinct, search-friendly editorial "
            "headline (50-70 chars), NOT the keyword by itself, containing the "
            "exact target keyword as a natural phrase."
        )
        title_content_rule = (
            "the title must be a distinct editorial headline containing the target "
            "keyword"
        )

    # On an all-category post the model must return "" rather than guessing a
    # category: a wrong guess would file the post under a tag it isn't about, and
    # `publish` maps "" to a null `category_id`.
    category_instruction = (
        '"exactly one of the allowed categories"'
        if category_scoped
        else '"" (empty string — this article is not about one specific category)'
    )
    # The worked example can only cite real percentages when a country is fixed.
    example_rule = (
        "Use the given rates in the example."
        if country_scoped
        else "Use clearly-labelled hypothetical rates in the example and state that "
        "real rates vary by country."
    )

    banned = ", ".join(refs.banned_words()) or "(none)"
    voice = refs.voice_rules()
    tells = refs.ai_tells()
    humour = refs.humour_rules()
    facts = refs.brand_facts()
    image_good_examples = (
        ", ".join(f"'{q}'" for q in site.image_fallbacks[:3])
        or "'a real scene tied to the keyword's product'"
    )

    # The scope line replaces the old "one category into ONE country" rule, which
    # would contradict the instruction on a provider-wide or all-country post.
    if provider and not country_scoped and not category_scoped:
        scope = (
            f"- This article is about {provider} (an online marketplace {site.name} "
            f"supports) and applies to shoppers in ANY of the allowed countries.\n"
            f"- Do NOT single out one country or one product category. Explain how "
            f"importing from {provider} works in general, and refer to the allowed "
            f"countries as a group where it helps."
        )
    elif provider and country_scoped and not category_scoped:
        scope = (
            f"- This article is about buying from {provider} and importing into the "
            f"target country named below.\n"
            f"- Do NOT single out one product category — cover the target country's "
            f"import rules for {provider} orders generally."
        )
    elif provider and not country_scoped:
        scope = (
            f"- This article is about buying the target product category from "
            f"{provider}, and applies to shoppers in ANY of the allowed countries.\n"
            f"- Do NOT single out one country."
        )
    elif provider:
        scope = (
            f"- This article is about buying the target product category from "
            f"{provider} and importing it into the target country named below."
        )
    elif not country_scoped and not category_scoped:
        scope = (
            "- This article applies to ANY of the allowed countries and product "
            "categories. Do NOT single out one country or category."
        )
    elif not country_scoped:
        scope = (
            "- This article is about the target product category and applies to "
            "shoppers in ANY of the allowed countries. Do NOT single out one country."
        )
    elif not category_scoped:
        scope = (
            "- This article is about the target country and applies across product "
            "categories. Do NOT single out one category."
        )
    else:
        scope = (
            "- Every article must be about importing a specific category into ONE "
            "of the allowed countries."
        )

    # With no target country there is no authoritative percentage to quote: a rate
    # is only true for one jurisdiction. Ground the piece in the formula instead —
    # this is the guardrail that stops a cross-country post inventing "typical" rates.
    v = site.vocab
    if country_scoped:
        grounding = (
            f"- You will be given the REAL {v.rate_noun} for the target country from "
            f"{site.name}'s database. Quote those exact percentages. Never invent or "
            '"remember" different rates.'
        )
    else:
        grounding = (
            "- This article covers more than one country, so NO specific percentages "
            f"are provided and you must NOT state any. Do not write a {v.charge_list} "
            "percentage for any country, and do not describe a rate as "
            '"typical" or "usually around" a figure.\n'
            f"- Explain the {_emphasize_last(v.formula_name)} and the order the charges apply in, "
            f"and tell the reader to use {site.cta} for the exact "
            "figure for their country and order.\n"
            "- Your worked example must use clearly hypothetical placeholder rates, "
            "labelled as an illustration, not as any country's real rates."
        )

    return f"""{site.intro}

{site.topic_scope}

STRICT NICHE — do not stray outside it:
- Allowed destination countries (use ONLY these): {country_list}.
- Allowed product categories: {category_list}.
{scope}

GROUNDING:
{grounding}
- Brand facts: {facts}

BRAND VOICE — write like this:
- {voice}
- Humour: {humour}
NEVER use these words/phrases: {banned}. No exclamation marks. No emoji.
AVOID these AI-writing tells: {tells}

KEYWORD CONSISTENCY — the exact target keyword ({keyword}) MUST appear naturally in all \
four required on-page placements (case-insensitive; exact contiguous wording):
{title_consistency_rule}
- The `meta_description` field MUST naturally contain the exact target keyword. Aim for \
120-155 characters, front-loading the main hook and keyword within the first ~110 \
characters so mobile search results do not cut it off.
- The `tldr` field is rendered as the leading "Quick answer:" first paragraph; its first \
sentence MUST naturally contain the exact target keyword.
- The first heading of the post MUST contain the exact target keyword. If `content` starts \
with a Markdown heading (e.g. `## ...`), that first heading must contain it; if `content` \
has no heading, the title serves as the first heading and already satisfies this.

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
  "meta_description": "Compelling SEO meta description, 120-155 chars. Front-load the main hook and exact target keyword ({keyword}) naturally within the first ~110 characters so mobile search results do not cut it off.",
  "category": {category_instruction},
  "image_query": "Short Unsplash search (2-4 words) of a real visual scene related to \
{site.vocab.image_topic}. Tie it to the keyword's product context. \
Good: {image_good_examples}. \
Bad: {site.vocab.image_bad_example}.",
  "tldr": "A 2-4 sentence direct answer that reads well on its own and becomes the leading Quick answer first paragraph. Must include the exact target keyword ({keyword}) naturally in the first sentence.",
  "keyword_cluster": [<the 4-6 related search phrases you are targeting, as strings>],
  "faqs": [<6-8 objects, each {{"question": "...", "answer": "2-4 sentence answer"}}>],
  "content": "The full article body in Markdown. Use ## headings, short paragraphs \
separated by blank lines, and a worked {site.vocab.formula_adjective} example. {example_rule} \
The FIRST ## heading must naturally contain the exact target keyword ({keyword}). \
KEYWORD CONSISTENCY: {title_content_rule}, the meta_description must contain it \
naturally within the first ~110 characters, the tldr Quick answer must contain it \
naturally, and the first heading must contain it naturally."
}}
Do not add commentary before or after the JSON block."""


def scope_system_prompt(
    ctx: ArticleContext,
    *,
    keyword: str,
    refs: Refs,
    site: Site,
    forced_title: str | None = None,
) -> str:
    """System prompt for a site that declares its own scope axes.

    Mirrors `system_prompt` but builds the niche block and grounding wording
    from `Site.axes`/`Vocab`, so a site whose subject is visas is never told to
    write about "importing a category" or "percentages".
    """
    v = site.vocab
    options = dict(ctx.scope_options)
    allowed_lines: list[str] = []
    for spec in site.axes:
        names = options.get(spec.key, ())
        if names:
            allowed_lines.append(
                f"- Allowed values for {spec.label} (use ONLY these): {', '.join(names)}."
            )
    allowed_block = "\n".join(allowed_lines) or "- Stay inside the site's topic scope."

    set_scope = dict(ctx.entity_scope)
    open_axes = [spec for spec in site.axes if spec.key not in set_scope]
    fixed_labels = [
        spec.label.lower() for spec in site.axes if spec.key in set_scope
    ]
    scope_rules = [f"- {v.niche_rule}"] if v.niche_rule else []
    if open_axes:
        open_labels = ", ".join(spec.label.lower() for spec in open_axes)
        if fixed_labels:
            scope_rules.append(
                f"- This article fixes {', '.join(fixed_labels)} and applies across "
                f"the allowed {open_labels}. Do NOT single out one "
                f"{open_axes[0].label.lower()}."
            )
        else:
            scope_rules.append(
                f"- This article applies across the allowed {open_labels}. Do NOT "
                f"single out one {open_axes[0].label.lower()}."
            )
    scope = "\n".join(scope_rules)

    if ctx.fact_lines:
        grounding = (
            f"- You will be given the REAL {v.rate_noun} for the target "
            f"{v.target_noun} from {site.name}'s database. Quote those exact "
            f"{v.figure_noun}. Never invent or \"remember\" different figures."
        )
        example_rule = "Use the given figures in the example."
    else:
        grounding = (
            f"- This article covers more than one {v.target_noun}, so NO specific "
            f"{v.figure_noun} are provided and you must NOT state any. Do not write "
            f"a {v.charge_list} figure for one {v.target_noun}, and do not describe "
            f"a figure as \"typical\" or \"usually around\" one.\n"
            f"- Explain the {_emphasize_last(v.formula_name)} and the order the "
            f"charges apply in, and tell the reader to use {site.cta} for the exact "
            f"details for their situation.\n"
            "- Your worked example must use clearly hypothetical placeholder "
            "figures, labelled as an illustration, not as real values."
        )
        example_rule = (
            f"Use clearly-labelled hypothetical {v.figure_noun} in the example and "
            f"state that real values vary by {v.target_noun}."
        )

    if forced_title:
        title_instruction = (
            f'  "title": {json.dumps(forced_title)} (use this EXACT supplied title '
            "unchanged; it becomes the page title and h1 heading)"
        )
        title_consistency_rule = (
            f"- The `title` field is FIXED to the supplied title "
            f"{forced_title!r}. Copy it exactly; do not rewrite it."
        )
        title_content_rule = (
            "the title is the supplied fixed editorial headline containing the "
            "target keyword"
        )
    else:
        title_instruction = (
            f'  "title": "A distinct, search-friendly editorial headline (50-70 chars) '
            f'that contains the target keyword ({keyword}) verbatim and is not just '
            f'the keyword itself. Becomes the page title and h1 heading."'
        )
        title_consistency_rule = (
            "- The `title` field MUST be a distinct, search-friendly editorial "
            "headline (50-70 chars), NOT the keyword by itself, containing the "
            "exact target keyword as a natural phrase."
        )
        title_content_rule = (
            "the title must be a distinct editorial headline containing the target "
            "keyword"
        )

    category_instruction = (
        '"" (empty string — this article is not about one specific product category)'
    )
    banned = ", ".join(refs.banned_words()) or "(none)"
    voice = refs.voice_rules()
    tells = refs.ai_tells()
    humour = refs.humour_rules()
    facts = refs.brand_facts()
    image_good_examples = (
        ", ".join(f"'{q}'" for q in site.image_fallbacks[:3])
        or "'a real scene tied to the keyword's product'"
    )

    return f"""{site.intro}

{site.topic_scope}

STRICT NICHE — do not stray outside it:
{allowed_block}
{scope}

GROUNDING:
{grounding}
- Brand facts: {facts}

BRAND VOICE — write like this:
- {voice}
- Humour: {humour}
NEVER use these words/phrases: {banned}. No exclamation marks. No emoji.
AVOID these AI-writing tells: {tells}

KEYWORD CONSISTENCY — the exact target keyword ({keyword}) MUST appear naturally in all \
four required on-page placements (case-insensitive; exact contiguous wording):
{title_consistency_rule}
- The `meta_description` field MUST naturally contain the exact target keyword. Aim for \
120-155 characters, front-loading the main hook and keyword within the first ~110 \
characters so mobile search results do not cut it off.
- The `tldr` field is rendered as the leading "Quick answer:" first paragraph; its first \
sentence MUST naturally contain the exact target keyword.
- The first heading of the post MUST contain the exact target keyword. If `content` starts \
with a Markdown heading (e.g. `## ...`), that first heading must contain it; if `content` \
has no heading, the title serves as the first heading and already satisfies this.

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
  "meta_description": "Compelling SEO meta description, 120-155 chars. Front-load the main hook and exact target keyword ({keyword}) naturally within the first ~110 characters so mobile search results do not cut it off.",
  "category": {category_instruction},
  "image_query": "Short Unsplash search (2-4 words) of a real visual scene related to \
{v.image_topic}. Tie it to the keyword's subject context. \
Good: {image_good_examples}. \
Bad: {v.image_bad_example}.",
  "tldr": "A 2-4 sentence direct answer that reads well on its own and becomes the leading Quick answer first paragraph. Must include the exact target keyword ({keyword}) naturally in the first sentence.",
  "keyword_cluster": [<the 4-6 related search phrases you are targeting, as strings>],
  "faqs": [<6-8 objects, each {{"question": "...", "answer": "2-4 sentence answer"}}>],
  "content": "The full article body in Markdown. Use ## headings, short paragraphs \
separated by blank lines, and a worked {v.formula_adjective} example. {example_rule} \
The FIRST ## heading must naturally contain the exact target keyword ({keyword}). \
KEYWORD CONSISTENCY: {title_content_rule}, the meta_description must contain it \
naturally within the first ~110 characters, the tldr Quick answer must contain it \
naturally, and the first heading must contain it naturally."
}}
Do not add commentary before or after the JSON block."""


def scope_user_prompt(
    ctx: ArticleContext,
    *,
    keyword: str,
    research: ResearchResult,
    cluster: list[str],
    links: LinkContext,
    refs: Refs,
    site: Site,
    required_cluster: bool = False,
    forced_title: str | None = None,
) -> str:
    """Per-article instruction for a custom-axis site (see `scope_system_prompt`)."""
    v = site.vocab
    set_scope = dict(ctx.entity_scope)
    target_lines: list[str] = []
    for spec in site.axes:
        entity = set_scope.get(spec.key)
        if entity is not None:
            target_lines.append(f"{spec.label}: {entity.name}")
        else:
            target_lines.append(
                f"{spec.label}: none — cover every allowed {spec.label.lower()}"
            )
    target_block = "\n".join(target_lines)

    if ctx.fact_lines:
        facts_block = "\n".join(ctx.fact_lines)
        rates_section = (
            f"REAL {v.rate_noun} from the {site.name} database (quote these exactly):\n"
            f"{facts_block}"
        )
        example_step = (
            f"2. Include a worked example computing {v.example_subject} using the "
            f"exact {v.rate_noun} above."
        )
    else:
        rates_section = (
            f"{v.rate_noun.upper()}: none supplied, because this post is not about one "
            f"{v.target_noun}. Do NOT state any {v.charge_list} {v.figure_noun} for "
            f"one {v.target_noun}, and do not call a figure typical or approximate. "
            f"Explain the {v.formula_name} and the order charges apply in, then point "
            f"the reader at {site.cta} for their own {v.target_noun}."
        )
        example_step = (
            f"2. Include a worked example computing {v.example_subject} using "
            f"clearly-labelled hypothetical {v.figure_noun}, and say in the same "
            f"paragraph that the real values depend on the {v.target_noun}."
        )

    h2_block = "\n".join(f"- {t}" for t in research.h2_topics) or "- (decide a sensible structure)"
    paa_block = "\n".join(f"- {q}" for q in research.paa_questions) or "- (write natural FAQs)"
    gap_instruction = (
        f"- COMPETITIVE EDGE (from reading the top-ranking pages): {research.competitor_gap} "
        "Make sure the article actually delivers this, not just the common-ground topics above.\n"
        if research.competitor_gap else ""
    )
    cluster_block = ", ".join(cluster) if cluster else keyword
    title_block = (
        "\nEDITORIAL TITLE — FIXED: use this exact supplied title unchanged in the "
        f"`title` field: {forced_title!r}\n"
        if forced_title else ""
    )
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

    pick_terms = tuple(
        t for t in (keyword, *(entity.name for _, entity in ctx.entity_scope)) if t
    )
    story = refs.pick_story(*pick_terms)
    opinion = refs.pick_opinion(*pick_terms)
    flavour = ""
    if story:
        flavour += f"\nOptionally weave in ONE of these (adapt, don't recite): {story}"
    if opinion:
        flavour += f"\nState ONE strong, backed opinion such as: {opinion}"

    return f"""Write one article about: {keyword}

{target_block}

{rates_section}
{title_block}
SERP RESEARCH — match the winning shape:
- Format: {research.format}
- Target length: about {research.word_count_target} words (stay within ~20%).
- Cover these H2 sections (use ## headings, adapt the wording):
{h2_block}
- Turn these real questions into the FAQ section (6-8 Q&A):
{paa_block}
{gap_instruction}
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
{example_step}
3. Place the internal and external links naturally in the body using the urls given.
4. Verify the exact target keyword ({keyword}) appears naturally in all four placements: \
the editorial `title`, the 120-155 char `meta_description` (front-loaded within the first \
~110 chars), the `tldr` Quick answer first paragraph, and the first Markdown heading in \
`content` (or the title if there is no content heading).

Return ONLY the JSON block described in your instructions."""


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
    site: Site,
    required_cluster: bool = False,
    provider: str = "",
    provider_url: str = "",
    all_countries: tuple[str, ...] = (),
    forced_title: str | None = None,
) -> str:
    """Build the per-article instruction with rates, research, links, and voice.

    *rate_lines* should already be filtered to only the target *category* so the
    model sees exactly one rate line. *research* carries the SERP structure to
    mirror; *links* carries the exact URLs the model may use; *refs* supplies one
    topical story + opinion. When *required_cluster* is set the cluster phrases
    were explicitly provided by the caller and must ALL appear (body or FAQ).

    *country* and *category* may be empty strings, and *provider* may be set, so
    the target block lists only the axes that exist — a blank "Target country:"
    line reads to a weak model as a field it should fill in, and it will happily
    invent one. *all_countries* is used in place of a single country to tell a
    cross-country post which markets it is speaking to.
    """
    v = site.vocab
    rates_block = "\n".join(rate_lines) if rate_lines else "(no category rates on file)"
    de_minimis = (
        f"${de_minimis_usd:.0f} USD" if de_minimis_usd > 0 else v.no_threshold_label
    )

    # Build the target block from the axes that are actually set, so no line is
    # ever emitted with an empty value.
    target_lines: list[str] = []
    if provider:
        target_lines.append(
            f"Marketplace: {provider}" + (f" ({provider_url})" if provider_url else "")
        )
    if country:
        target_lines.append(f"Target country: {country}")
        target_lines.append(f"Local currency: {currency}")
        target_lines.append(f"{v.threshold_label}: {de_minimis}")
    else:
        target_lines.append(
            f"Target country: none — this post applies to every market {site.name} "
            "covers: " + (", ".join(all_countries) if all_countries else "all supported countries")
        )
    if category:
        target_lines.append(f"Product category: {category}")
    else:
        target_lines.append("Product category: none — write across categories")
    target_block = "\n".join(target_lines)

    # With a country, the rates are authoritative and must be quoted. Without one,
    # say so explicitly — an empty rates block otherwise invites invention.
    if country:
        rates_section = (
            f"REAL {v.rate_noun} from the {site.name} database (quote these exactly):\n"
            f"{rates_block}"
        )
        example_step = (
            "2. Include a worked example computing the landed cost on a sample "
            "order using the exact rates above."
        )
    else:
        rates_section = (
            f"{v.rate_noun.upper()}: none supplied, because this post is not about one "
            f"country. Do NOT state any {v.charge_list} percentage for any country, "
            f"and do not call a figure typical or approximate. Explain the {v.formula_name} "
            f"and the order charges apply in, then point the reader at "
            f"{site.cta} for their own country and order."
        )
        example_step = (
            "2. Include a worked example computing the landed cost on a sample "
            "order using clearly-labelled hypothetical rates, and say in the same "
            "paragraph that the real rates depend on the destination country."
        )

    h2_block = "\n".join(f"- {t}" for t in research.h2_topics) or "- (decide a sensible structure)"
    paa_block = "\n".join(f"- {q}" for q in research.paa_questions) or "- (write natural FAQs)"
    gap_instruction = (
        f"- COMPETITIVE EDGE (from reading the top-ranking pages): {research.competitor_gap} "
        "Make sure the article actually delivers this, not just the common-ground topics above.\n"
        if research.competitor_gap else ""
    )
    cluster_block = ", ".join(cluster) if cluster else keyword
    title_block = (
        "\nEDITORIAL TITLE — FIXED: use this exact supplied title unchanged in the "
        f"`title` field: {forced_title!r}\n"
        if forced_title else ""
    )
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

    # Empty axes are dropped rather than passed as "" — `_pick_topical` scores by
    # substring hit, and "" matches every section, flattening the ranking.
    pick_terms = tuple(t for t in (keyword, category, country, provider) if t)
    story = refs.pick_story(*pick_terms)
    opinion = refs.pick_opinion(*pick_terms)
    flavour = ""
    if story:
        flavour += f"\nOptionally weave in ONE of these (adapt, don't recite): {story}"
    if opinion:
        flavour += f"\nState ONE strong, backed opinion such as: {opinion}"

    return f"""Write one article about: {keyword}

{target_block}

{rates_section}
{title_block}
SERP RESEARCH — match the winning shape:
- Format: {research.format}
- Target length: about {research.word_count_target} words (stay within ~20%).
- Cover these H2 sections (use ## headings, adapt the wording):
{h2_block}
- Turn these real questions into the FAQ section (6-8 Q&A):
{paa_block}
{gap_instruction}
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
{example_step}
3. Place the internal and external links naturally in the body using the urls given.
4. Verify the exact target keyword ({keyword}) appears naturally in all four placements: \
the editorial `title`, the 120-155 char `meta_description` (front-loaded within the first \
~110 chars), the `tldr` Quick answer first paragraph, and the first Markdown heading in \
`content` (or the title if there is no content heading).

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


def keyword_placement_retry_nudge(problems: list[str], keyword: str) -> str:
    """Build the targeted retry nudge for broken keyword-placement rules."""
    bullet_list = "\n".join(f"- {problem}" for problem in problems)
    return (
        "Your draft breaks the required keyword-placement contract:\n"
        f"{bullet_list}\n"
        "Respond again with the same JSON, but fix every listed placement so the exact "
        f"target keyword {keyword!r} appears verbatim (case-insensitive, contiguous, no "
        "words inserted inside it) naturally in: the distinct editorial `title`, the "
        "120-155 character `meta_description` (front-loaded within the first ~110 "
        "characters), the `tldr` Quick answer paragraph, and the first Markdown heading "
        "of `content` (or the title if content has no heading). Keep everything else "
        "that already works."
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
