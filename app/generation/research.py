"""Competitor research + keyword-cluster building.

Two halves of brief's "research before you write" stages, translated for a weak
model and a DB-grounded niche:

- `build_cluster` is pure Python — there's no keywords.csv to scan, so we derive
  a same-intent cluster deterministically from the country/category/currency. No
  agent call, no parse risk, zero latency.
- `research_serp` is the one stage that reads the competition: it asks the
  OpenClaw agent to search the keyword, open the top 1-5 ORGANIC results — the
  positions actually being targeted — with `web_fetch`, and report back their
  real structure (not a guess at it) plus the **gap**: what they all cover (so
  the article doesn't skip it) and what they miss or skimp on, which the
  article can own using the site's own data (real rates, a worked example, the
  calculator). That gap becomes part of the outline (`h2_topics`) and a short
  explicit note (`competitor_gap`) the writer is told to act on.

  The output is still a *small* JSON (format, word-count target, H2 topics, PAA
  questions, gap, pages actually read) — small output = high parse reliability
  even though the research behind it is now real page reads, not snippets.
  Every field degrades to a deterministic fallback, and a total failure (search
  down, every fetch blocked) returns a fully-templated `ResearchResult` with
  `pages_read=0`, so a flaky run never hard-fails and the caller can see, from
  that field alone, whether the competitive edge was actually applied.
"""

from __future__ import annotations

import json
import re
import string

from config import Config
from ..clients import llm
from ..models import Country, Entity, Provider, ResearchResult
from ..sites import Site, Vocab

# ── Cluster (pure Python) ────────────────────────────────────────────────────


def build_cluster(
    keyword: str,
    country: Country | None,
    category: str | None,
    provider: Provider | None = None,
    vocab: Vocab | None = None,
    *,
    entity_scope: tuple[tuple[str, Entity], ...] = (),
    site: Site | None = None,
) -> list[str]:
    """Build a 4–6 phrase same-intent keyword cluster.

    Seeds templated variants from whichever axes are set, dedupes against the
    primary, and always returns the primary first. Deterministic and offline.

    The templates are chosen per shape so no phrase contains a dangling axis:
    country+category gives the classic geo cluster; a provider-only target gives
    marketplace-intent phrases ("AliExpress import duty", "does AliExpress charge
    customs"); mixed targets combine both. *vocab* supplies the site's own
    terminology (defaults to DutyPricing's words if not given) so a phrase
    never says "VAT" or "de minimis" for a site that charges MPF/HMF and calls
    its threshold something else entirely.
    """
    v = vocab or (site.vocab if site else Vocab())
    if entity_scope and site is not None:
        return _build_scope_cluster(keyword, entity_scope, site)
    c = country.name if country else ""
    cat = category or ""
    prov = provider.name if provider else ""

    candidates = [keyword]
    if prov and c and cat:
        candidates += [
            f"{prov} {cat} import duty {c}",
            f"{prov} customs fees {c}",
            f"buying {cat} from {prov} in {c}",
            f"{prov} {cat} {v.rate_noun} {c}",
            f"does {prov} charge import tax in {c}",
        ]
    elif prov and c:
        candidates += [
            f"{prov} import duty {c}",
            f"{prov} customs fees {c}",
            f"does {prov} charge import tax in {c}",
            f"{prov} shipping to {c} taxes",
            f"{prov} {v.threshold_label.lower()} {c}",
        ]
    elif prov and cat:
        candidates += [
            f"{prov} {cat} import duty",
            f"{prov} {cat} customs fees",
            f"does {prov} charge import tax on {cat}",
            f"buying {cat} from {prov}",
            f"{prov} {cat} {v.rate_noun}",
        ]
    elif prov:
        candidates += [
            f"{prov} import duty",
            f"{prov} customs fees",
            f"does {prov} charge import tax",
            f"{prov} shipping taxes",
            f"{prov} landed cost",
        ]
    elif c and cat:
        candidates += [
            f"{cat} import duty {c}",
            f"{cat} {v.rate_noun} {c}",
            f"how much is duty on {cat} in {c}",
            f"{c} customs {cat}",
            f"{cat} {v.threshold_label.lower()} {c}",
            f"import tax on {cat} in {c}",
        ]
    elif c:
        candidates += [
            f"import duty {c}",
            f"{c} customs charges",
            f"how much is import tax in {c}",
            f"{c} {v.threshold_label.lower()}",
            f"{c} landed cost calculator",
        ]
    elif cat:
        candidates += [
            f"{cat} import duty",
            f"{cat} {v.rate_noun}",
            f"how much is duty on {cat}",
            f"importing {cat} customs",
            f"{cat} landed cost",
        ]

    seen: set[str] = set()
    cluster: list[str] = []
    for phrase in candidates:
        key = phrase.strip().casefold()
        if key and key not in seen:
            seen.add(key)
            cluster.append(phrase.strip())
        if len(cluster) >= 6:
            break
    # Guarantee at least 4 (the primary plus templates always exceed this, but
    # be defensive against an empty keyword).
    return cluster[: max(4, min(6, len(cluster)))]


def _build_scope_cluster(
    keyword: str,
    entity_scope: tuple[tuple[str, Entity], ...],
    site: Site,
) -> list[str]:
    """Templated cluster for a custom-axis site (see `build_cluster`)."""
    values = _scope_values(entity_scope, site, keyword)
    candidates = [keyword]
    for template in site.vocab.cluster_templates:
        rendered = render_template(template, values)
        if rendered:
            candidates.append(rendered)
    # Always give the fallback generics a chance if templates are sparse.
    for _, entity in entity_scope:
        if keyword:
            candidates.append(f"{keyword} {entity.name}")
    if site.vocab.rate_noun:
        candidates.append(f"{keyword} {site.vocab.rate_noun}")
    candidates.append(f"{keyword} guide")

    seen: set[str] = set()
    cluster: list[str] = []
    for phrase in candidates:
        key = phrase.strip().casefold()
        if key and key not in seen:
            seen.add(key)
            cluster.append(phrase.strip())
        if len(cluster) >= 6:
            break
    return cluster[: max(4, min(6, len(cluster)))]


# ── SERP research (agent call) ───────────────────────────────────────────────

_FORMATS = ("guide", "list", "tutorial", "comparison", "news")
_WC_MIN, _WC_MAX, _WC_DEFAULT = 900, 1800, 1200
_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

# The positions actually worth reading: enough to see what's competed over,
# few enough to stay fast and cheap, and matched to the ranks being targeted.
_MAX_COMPETITORS = 5
_GAP_MAX_CHARS = 400


def render_template(template: str, values: dict[str, str]) -> str | None:
    """Format *template* with *values*, or None if a placeholder is missing."""
    fields = {
        field for _, field, _, _ in string.Formatter().parse(template) if field is not None
    }
    if not fields <= values.keys():
        return None
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return None


def _scope_values(
    entity_scope: tuple[tuple[str, Entity], ...], site: Site, keyword: str = ""
) -> dict[str, str]:
    v = site.vocab
    values: dict[str, str] = {
        "keyword": keyword,
        "charge_list": v.charge_list,
        "rate_noun": v.rate_noun,
        "formula_name": v.formula_name,
        "site": site.name,
        "cta": site.cta,
    }
    for axis, entity in entity_scope:
        values[axis] = entity.name
        values[f"{axis}_key"] = entity.key
    return values


def subject_line(
    country: str, category: str, provider: str, vocab: Vocab | None = None
) -> str:
    """One sentence describing the article's subject from the axes that are set.

    Built by composition rather than a format string with holes so a missing
    axis never leaves the model reading "importing  into " — a prompt artefact
    that reliably degrades a weak model's output.
    """
    v = vocab or Vocab()
    goods = f"{category} " if category else "goods "
    where = f"into {country} " if country else ""
    via = f"bought from {provider} " if provider else ""
    return f"This is about importing {goods}{via}{where}({v.charge_list}, {v.rate_noun})."


def _subject_line(country: str, category: str, provider: str, vocab: Vocab | None = None) -> str:
    return subject_line(country, category, provider, vocab)


def _scope_subject_line(
    entity_scope: tuple[tuple[str, Entity], ...], site: Site, keyword: str = ""
) -> str:
    v = site.vocab
    values = _scope_values(entity_scope, site, keyword)
    if v.research_subject_template:
        rendered = render_template(v.research_subject_template, values)
        if rendered:
            return rendered
    parts: list[str] = []
    for axis, entity in entity_scope:
        spec = site.axis(axis)
        label = spec.label if spec else axis
        parts.append(f"{label}: {entity.name}")
    subject = "; ".join(parts) if parts else "(no scope)"
    return f"This is about {subject} ({v.charge_list}, {v.rate_noun})."


def _research_prompt_body(keyword: str, subject_line_text: str) -> str:
    return f"""You are doing SEO competitor research for one blog article, for a \
site that is going to try to outrank what is currently on page one.

Topic: {keyword}
{subject_line_text}

1. Search the web for this exact topic.
2. From the results, take the ORGANIC pages ranking in positions 1-5 (skip ads
   and anything that isn't a real result). Open each one with web_fetch and
   read it — not just the search snippet.
3. For each page you open, note its heading structure and roughly how long it
   is.
4. Work out two things from what you read:
   - COMMON GROUND: the points nearly all of them cover. The new article must
     cover these too, or it will look thin next to them.
   - THE GAP: something several of them get wrong, leave vague, skip
     entirely, or explain worse than this site's own data can. This is the
     one or two things the new article should do that the competing pages do
     not — a sharper worked example, a real rate table instead of a vague
     range, a question none of them actually answer. Be specific to what you
     actually read, not a generic claim.

If you cannot open any pages (search fails, every fetch is blocked), say so in
"gap" and set "pages_read" to 0 rather than guessing.

Return ONLY a JSON object in a ```json fenced block with exactly these keys:
{{
  "format": "one of: guide, list, tutorial, comparison, news",
  "word_count_target": <integer, the typical length of the pages you read, 900-1800>,
  "h2_topics": [<5-8 short H2 section titles: the common ground PLUS 1-2 that cover the gap>],
  "paa_questions": [<5-8 real questions people ask about this, as strings>],
  "gap": "<1-2 sentences: what the top pages miss and how this article should cover it instead>",
  "pages_read": <integer, how many competitor pages you actually opened with web_fetch, 0-5>
}}
Do not add any commentary before or after the JSON block."""


def _research_prompt(
    keyword: str, country: str, category: str, provider: str = "", vocab: Vocab | None = None
) -> str:
    """The competitor-research instruction: search, open real pages, find the gap."""
    return _research_prompt_body(keyword, subject_line(country, category, provider, vocab))


def _fallback(keyword: str, country: str, category: str, provider: str = "") -> ResearchResult:
    """Deterministic research result when the agent/search fails.

    Templated H2s and an empty PAA list — enough for the writer to produce a
    structured article grounded in the DB rates even with no search.

    The H2s are assembled from the axes that are set: a provider-only post gets
    marketplace-shaped sections ("How <provider> calculates fees") instead of the
    country-specific ones, so a fallback never emits a heading with a blank in it.
    """
    goods = category or "imports"
    h2: list[str] = []

    if provider:
        h2.append(f"Does {provider} charge import duty?")
        h2.append(f"How {provider} handles taxes and fees at checkout")
    if country:
        h2.append(f"How much is import duty on {goods} in {country}?")
    elif not provider:
        h2.append(f"How much is import duty on {goods}?")

    h2.append(f"What taxes apply to {goods}")
    h2.append("How the landed cost is calculated")
    h2.append(
        f"De-minimis and thresholds in {country}" if country
        else "De-minimis thresholds and when they apply"
    )
    h2.append("A worked landed-cost example")
    h2.append("How to reduce surprises at customs")

    return ResearchResult(
        format="guide",
        word_count_target=_WC_DEFAULT,
        h2_topics=tuple(h2[:8]),
        paa_questions=(),
        competitor_gap="",
        pages_read=0,
    )


def _scope_fallback_h2(
    keyword: str,
    entity_scope: tuple[tuple[str, Entity], ...],
    site: Site,
) -> tuple[str, ...]:
    values = _scope_values(entity_scope, site, keyword)
    topics: list[str] = []
    for template in site.vocab.fallback_h2_topics:
        rendered = render_template(template, values)
        if rendered and rendered.strip():
            topics.append(rendered.strip())
    if len(topics) < 3:
        v = site.vocab
        names = " / ".join(entity.name for _, entity in entity_scope) or keyword
        generics = [
            keyword,
            f"What {v.charge_list} apply to {names}",
            f"How {v.formula_name} works for {names}",
            f"Key rules and documents for {names}",
            f"A worked example for {names}",
        ]
        for topic in generics:
            if topic.strip() and topic.strip() not in topics:
                topics.append(topic.strip())
            if len(topics) >= 6:
                break
    return tuple(topics[:8])


def _coerce(
    obj: dict,
    keyword: str,
    country: str,
    category: str,
    provider: str = "",
    *,
    fallback_h2: tuple[str, ...] | None = None,
) -> ResearchResult:
    """Validate/clamp a parsed research object into a ResearchResult."""
    fmt = str(obj.get("format", "")).strip().lower()
    if fmt not in _FORMATS:
        fmt = "guide"

    try:
        wc = int(obj.get("word_count_target", _WC_DEFAULT))
    except (TypeError, ValueError):
        wc = _WC_DEFAULT
    wc = max(_WC_MIN, min(_WC_MAX, wc))

    def _strlist(value) -> tuple[str, ...]:
        if not isinstance(value, list):
            return ()
        return tuple(str(x).strip() for x in value if str(x).strip())

    h2 = _strlist(obj.get("h2_topics"))
    paa = _strlist(obj.get("paa_questions"))

    # If the model returned no usable H2s, fall back to templated ones.
    if len(h2) < 3:
        h2 = fallback_h2 or _fallback(keyword, country, category, provider).h2_topics

    gap = str(obj.get("gap", "")).strip()[:_GAP_MAX_CHARS]

    try:
        pages_read = int(obj.get("pages_read", 0))
    except (TypeError, ValueError):
        pages_read = 0
    pages_read = max(0, min(_MAX_COMPETITORS, pages_read))

    return ResearchResult(
        format=fmt,
        word_count_target=wc,
        h2_topics=h2[:8],
        paa_questions=paa[:8],
        competitor_gap=gap,
        pages_read=pages_read,
    )


def _extract_json(text: str) -> dict | None:
    """Pull the first JSON object from model output, or None."""
    candidates: list[str] = []
    fenced = _FENCED_JSON.search(text)
    if fenced:
        candidates.append(fenced.group(1))
    first, last = text.find("{"), text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first : last + 1])
    for raw in candidates:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def research_serp(
    cfg: Config,
    keyword: str,
    country: Country | None,
    category: str | None,
    provider: Provider | None = None,
    vocab: Vocab | None = None,
) -> tuple[ResearchResult, bool]:
    """Research the SERP for one article via the web_search agent.

    Every axis is optional — a provider-only post researches "does AliExpress
    charge import duty" with no country in the query at all.

    Returns ``(result, used_fallback)`` — `used_fallback` is True when the agent
    errored or returned unparseable output and the deterministic template was
    used instead, so the caller can surface it in the progress trace.
    """
    c = country.name if country else ""
    cat = category or ""
    prov = provider.name if provider else ""

    messages = [{"role": "user", "content": _research_prompt(keyword, c, cat, prov, vocab)}]
    try:
        text = llm.chat(cfg, messages, stage="research")
    except llm.LLMError:
        return _fallback(keyword, c, cat, prov), True

    obj = _extract_json(text)
    if obj is None:
        return _fallback(keyword, c, cat, prov), True

    return _coerce(obj, keyword, c, cat, prov), False


def research_scope_serp(
    cfg: Config,
    keyword: str,
    entity_scope: tuple[tuple[str, Entity], ...],
    site: Site,
) -> tuple[ResearchResult, bool]:
    """Research the SERP for a custom-axis target (see `research_serp`)."""
    fallback_h2 = _scope_fallback_h2(keyword, entity_scope, site)
    messages = [
        {
            "role": "user",
            "content": _research_prompt_body(
                keyword, _scope_subject_line(entity_scope, site, keyword)
            ),
        }
    ]
    try:
        text = llm.chat(cfg, messages, stage="research")
    except llm.LLMError:
        return _coerce({}, keyword, "", "", fallback_h2=fallback_h2), True

    obj = _extract_json(text)
    if obj is None:
        return _coerce({}, keyword, "", "", fallback_h2=fallback_h2), True

    return _coerce(obj, keyword, "", "", fallback_h2=fallback_h2), False
