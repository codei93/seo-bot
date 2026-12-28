"""Builds the tax context that grounds each article.

The actual web search happens *inside* the agent turn (the agent calls the
web_search tool). This module's job is the other half of the niche: assembling
the target country's real rate facts (from the site's `data.json`) into
human-readable lines the prompt can inject, so the model sees "Electronics:
25% import duty, ..." rather than inventing figures.

A post is scoped by up to three optional axes — country, category, provider —
so the context builder degrades gracefully: with no country there are no
authoritative percentages, and the prompt is grounded in the landed-cost formula
instead. See `ArticleContext` for the shape.
"""

from __future__ import annotations

import random
import re
from typing import Iterable

from ..facts import SiteData
from ..models import ArticleContext, Category, Country, Entity, Provider
from ..sites import Site

# Collapses any run of whitespace to a single space (for keyword matching).
_WS = re.compile(r"\s+")


def build_context(
    country: Country | None,
    categories: list[Category],
    data: SiteData,
    provider: Provider | None = None,
) -> ArticleContext:
    """Assemble grounded context for one article.

    With a *country*: asks the site's facts for each category's rate line (the
    fact scoped to exactly that country + category) and formats one line per
    category. Only categories with such a fact are offered to the model, so it
    can't pick a category we have no figures for.

    Without a country (a provider-only or all-country post): there are no
    authoritative percentages to inject — one country's rate would be wrong for
    every other — so `rate_lines` stays empty and every category is offered
    instead. The writer grounds such a post in the site's reference facts
    rather than in specific figures.
    """
    if country is None:
        return ArticleContext(
            country=None,
            rate_lines=[],
            category_names=[c.name for c in categories],
            provider=provider,
        )

    lines: list[str] = []
    names: list[str] = []

    for cat in categories:
        facts = data.facts_for({"country": country.id, "category": cat.id}, exact=True)
        if not facts:
            continue
        names.append(cat.name)
        lines.append(f"- {cat.name}: " + "; ".join(f.text for f in facts))

    return ArticleContext(
        country=country, rate_lines=lines, category_names=names, provider=provider
    )


def build_scope_context(
    site: Site,
    data: SiteData,
    entity_scope: tuple[tuple[str, Entity], ...],
) -> ArticleContext:
    """Assemble grounded context for a site that declares its own scope axes.

    Facts are matched by the axis keys present in *entity_scope* (queried
    non-exactly, so a route-level fact and a more specific override both apply).
    Every axis declared on the site is offered in `scope_options` so the writer
    knows the allowed values even for axes this post leaves open.
    """
    scope = {axis: entity.key for axis, entity in entity_scope}
    lines: list[str] = []
    for fact in data.facts_for(scope):
        label = f"{fact.label}: " if fact.label else ""
        meta = [part for part in (fact.source, f"updated {fact.updated}" if fact.updated else "") if part]
        suffix = f" ({'; '.join(meta)})" if meta else ""
        lines.append(f"- {label}{fact.text}{suffix}")
    options = tuple(
        (spec.key, tuple(entity.name for entity in data.entities(spec.key)))
        for spec in site.axes
    )
    return ArticleContext(
        country=None,
        rate_lines=[],
        category_names=[],
        entity_scope=entity_scope,
        fact_lines=tuple(lines),
        scope_options=options,
    )


def subject(ctx: ArticleContext) -> str:
    """A human label for what this article is about, for errors and traces.

    Falls back through the axes so a message always names something: the
    scope entities, else the country, else the provider, else a generic label.
    """
    if ctx.entity_scope:
        return " · ".join(entity.name for _, entity in ctx.entity_scope)
    if ctx.country:
        return ctx.country.name
    if ctx.provider:
        return ctx.provider.name
    return "(no country or provider)"


def pick_category(ctx: ArticleContext, chosen: str | None = None) -> str | None:
    """Select the category for one article, or None for an all-category post.

    If *chosen* is given it is validated against the available categories
    (case-insensitive). Otherwise, for a country-scoped post a random category
    is picked so repeated runs distribute across categories instead of always
    landing on the same one.

    Returns ``None`` when there is no country and no explicit choice: a
    provider-only post ("how AliExpress shipping fees work") is deliberately
    category-agnostic, and inventing a category for it would both narrow the
    article and file it under a tag it doesn't earn.

    Raises ``ValueError`` when *chosen* doesn't match any available category.
    """
    if ctx.entity_scope:
        if chosen:
            raise ValueError(
                f"Category {chosen!r} not available for {subject(ctx)}: "
                "this site uses its own scope axes instead of categories."
            )
        return None
    if chosen:
        match = [n for n in ctx.category_names if n.casefold() == chosen.casefold()]
        if not match:
            raise ValueError(
                f"Category {chosen!r} not available for {subject(ctx)}. "
                f"Available: {', '.join(ctx.category_names)}"
            )
        return match[0]
    # No country → no rate lines to anchor a category pick; stay category-free.
    if ctx.country is None:
        return None
    return random.choice(ctx.category_names)


def filter_rate_lines(ctx: ArticleContext, category: str | None) -> list[str]:
    """Return only the rate line matching *category*.

    Empty when *category* is None (an all-category post has no single rate line
    to quote) or when the context carries no rates at all.
    """
    if not category:
        return []
    return [l for l in ctx.rate_lines if l.strip().startswith(f"- {category}:")]


# ── Secondary-keyword coverage ───────────────────────────────────────────────
# When the caller *provides* secondary keywords (CLI --secondary-keywords or the
# seo_keywords.secondary_keywords column), every one is a hard requirement: it
# must appear verbatim in the finished article. The writer validates against
# `missing_keywords` (retrying the model with the specifics) and, as a last
# resort, closes any remaining gap deterministically with `backfill_faqs` so a
# provided keyword is never silently dropped.


def normalize(text: str) -> str:
    """Casefold and collapse whitespace, for exact-but-forgiving matching.

    We match keywords case-insensitively and ignore incidental whitespace
    differences (line wraps, double spaces) but nothing else — a phrase counts
    as present only if it appears verbatim otherwise.
    """
    return _WS.sub(" ", text).strip().casefold()


def title_keyword_problem(title: str, keyword: str) -> str | None:
    """Return why *title* breaks the editorial-headline contract, or None.

    The title must be a distinct editorial headline — not the target keyword by
    itself — while still containing the exact keyword as a contiguous phrase,
    matched case-insensitively with incidental whitespace ignored.
    """
    n_title = normalize(title)
    n_keyword = normalize(keyword)
    if not n_keyword:
        return None
    if n_keyword not in n_title:
        return f"The title {title!r} must contain the target keyword {keyword!r}."
    if n_title == n_keyword:
        return (
            f"The title must be a distinct editorial headline, not just the "
            f"keyword {keyword!r}."
        )
    return None


def meta_description_keyword_problem(meta_description: str, keyword: str) -> str | None:
    """The meta description must naturally include the exact target keyword."""
    if not normalize(keyword):
        return None
    if normalize(keyword) not in normalize(meta_description):
        return (
            f"The meta_description {meta_description!r} must contain the target "
            f"keyword {keyword!r} naturally."
        )
    return None


def quick_answer_keyword_problem(tldr: str, keyword: str) -> str | None:
    """The leading Quick answer paragraph (the TL;DR) must include the keyword."""
    if not normalize(keyword):
        return None
    if normalize(keyword) not in normalize(tldr):
        return (
            f"The tldr / Quick answer paragraph must contain the target keyword "
            f"{keyword!r} naturally."
        )
    return None


_ATX_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")


def first_markdown_heading(content: str) -> str | None:
    """Return the text of the first ATX Markdown heading outside code fences."""
    in_fence = False
    for line in content.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _ATX_HEADING.match(line)
        if match:
            return match.group(1).strip()
    return None


def first_heading_keyword_problem(content: str, keyword: str) -> str | None:
    """The first content heading must contain the keyword when content has one.

    If the content has no Markdown heading, the article title is the post's
    first heading and the title check covers it. If content does have a first
    heading (often an H2 titled like the page or an introduction), the exact
    keyword must appear in that heading.
    """
    if not normalize(keyword):
        return None
    heading = first_markdown_heading(content)
    if heading is None:
        return None
    if normalize(keyword) not in normalize(heading):
        return (
            f"The first heading {heading!r} must contain the target keyword "
            f"{keyword!r} naturally."
        )
    return None


def keyword_placement_problems(
    *,
    title: str,
    meta_description: str,
    tldr: str,
    content: str,
    keyword: str,
) -> list[str]:
    """Return every hard keyword-placement violation for one draft.

    The same target keyword must appear naturally in the title, meta
    description, Quick answer paragraph (``tldr``), and first heading of the
    post (content's first heading when present, otherwise the title check).
    """
    if not normalize(keyword):
        return []
    problems: list[str] = []
    for problem in (
        title_keyword_problem(title, keyword),
        meta_description_keyword_problem(meta_description, keyword),
        quick_answer_keyword_problem(tldr, keyword),
        first_heading_keyword_problem(content, keyword),
    ):
        if problem:
            problems.append(problem)
    return problems


def _article_haystack(content: str, tldr: str, faqs: tuple[dict, ...]) -> str:
    """Normalized concatenation of all reader-visible article text.

    Body *content* + the *tldr* (which ships as the leading "Quick answer"
    block) + every FAQ question/answer — the full surface a reader or search
    engine sees, against which keyword presence is judged.
    """
    faq_text = " ".join(
        f"{f.get('question', '')} {f.get('answer', '')}" for f in faqs
    )
    return normalize(f"{content} {tldr} {faq_text}")


def missing_keywords(
    content: str,
    tldr: str,
    faqs: tuple[dict, ...],
    required: Iterable[str],
) -> list[str]:
    """Return the required phrases absent from the article's full text.

    Presence is judged against the full reader-visible surface (body + tldr +
    FAQs). Order is preserved and duplicates are dropped. An empty *required*
    yields ``[]`` (the no-op path for auto-generated clusters, which stay
    best-effort).
    """
    haystack = _article_haystack(content, tldr, faqs)

    missing: list[str] = []
    seen: set[str] = set()
    for phrase in required:
        norm = normalize(phrase)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        if norm not in haystack:
            missing.append(phrase.strip())
    return missing


def count_present(
    content: str,
    tldr: str,
    faqs: tuple[dict, ...],
    phrases: Iterable[str],
) -> tuple[int, int]:
    """Return ``(present, total)`` for *phrases* across the article text.

    *total* counts the distinct non-empty phrases supplied; *present* counts how
    many of them appear verbatim (case-insensitive) in the reader-visible text.
    Used to report primary/secondary keyword usage on the console regardless of
    whether the cluster was caller-provided or auto-generated.
    """
    haystack = _article_haystack(content, tldr, faqs)

    present = 0
    total = 0
    seen: set[str] = set()
    for phrase in phrases:
        norm = normalize(phrase)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        total += 1
        if norm in haystack:
            present += 1
    return present, total


def backfill_faqs(
    faqs: tuple[dict, ...],
    missing: Iterable[str],
    country: str | None,
    cta: str = "the calculator",
    vocab: "Vocab | None" = None,
    scope_label: str | None = None,
) -> tuple[dict, ...]:
    """Append one natural FAQ per still-missing phrase so none is ever dropped.

    The deterministic last resort after the model has had its retries. Each new
    FAQ's question is the exact phrase turned into a question (so the phrase
    appears verbatim), with a short answer grounded in the target *country* —
    one FAQ per phrase, appended after the existing ones. Phrases already covered
    add nothing.

    *country* is None on a provider-only post, in which case the answer is phrased
    for any destination rather than naming a country the article never scoped to.
    *cta* names the site's tool in the closing sentence (e.g. "the DutyPricing
    calculator"). *vocab* supplies the site's own charge names (defaults to
    DutyPricing's duty/VAT/excise/levy if not given) so this never tells a
    reader to "budget for VAT" on a site that doesn't charge any.
    """
    from ..sites import Vocab

    v = vocab or Vocab()
    names = v.charge_names
    if not names:
        charges = "any applicable charges"
    elif len(names) == 1:
        charges = names[0]
    else:
        charges = ", ".join(names[:-1]) + f" and {names[-1]}"

    additions: list[dict] = []
    # Provider-only posts have no destination country to name in the answer.
    destination = f"into {country}" if country else "into most destination countries"
    for phrase in missing:
        phrase = phrase.strip()
        if not phrase:
            continue
        question = phrase[0].upper() + phrase[1:]
        if not question.endswith("?"):
            question += "?"
        if v.faq_answer_template:
            answer = v.faq_answer_template.format(
                charges=charges,
                cta=cta,
                scope=scope_label or "Travellers",
            )
        else:
            answer = (
                f"Yes. Commercial imports {destination} are assessed for import "
                f"tax, so budget for {charges} on the customs value. "
                f"Use {cta} to get the exact figure for your order."
            )
        additions.append({"question": question, "answer": answer})
    return faqs + tuple(additions)
