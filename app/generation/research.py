"""SERP research + keyword-cluster building.

Two halves of brief's "research before you write" stages, translated for a weak
model and a DB-grounded niche:

- `build_cluster` is pure Python — there's no keywords.csv to scan, so we derive
  a same-intent cluster deterministically from the country/category/currency. No
  agent call, no parse risk, zero latency.
- `research_serp` is the one stage that uses the `web_search` tool: a dedicated
  agent call returning a *small* JSON (format, word-count target, H2 topics, PAA
  questions). Small output = high parse reliability. Every field degrades to a
  deterministic fallback, and a total failure returns a fully-templated
  `ResearchResult`, so a flaky search never hard-fails the run.
"""

from __future__ import annotations

import json
import re

from config import Config
from ..clients import openclaw
from ..models import Country, Provider, ResearchResult

# ── Cluster (pure Python) ────────────────────────────────────────────────────


def build_cluster(
    keyword: str,
    country: Country | None,
    category: str | None,
    provider: Provider | None = None,
) -> list[str]:
    """Build a 4–6 phrase same-intent keyword cluster.

    Seeds templated variants from whichever axes are set, dedupes against the
    primary, and always returns the primary first. Deterministic and offline.

    The templates are chosen per shape so no phrase contains a dangling axis:
    country+category gives the classic geo cluster; a provider-only target gives
    marketplace-intent phrases ("AliExpress import duty", "does AliExpress charge
    customs"); mixed targets combine both.
    """
    c = country.name if country else ""
    cat = category or ""
    prov = provider.name if provider else ""

    candidates = [keyword]
    if prov and c and cat:
        candidates += [
            f"{prov} {cat} import duty {c}",
            f"{prov} customs fees {c}",
            f"buying {cat} from {prov} in {c}",
            f"{prov} {cat} VAT {c}",
            f"does {prov} charge import tax in {c}",
        ]
    elif prov and c:
        candidates += [
            f"{prov} import duty {c}",
            f"{prov} customs fees {c}",
            f"does {prov} charge import tax in {c}",
            f"{prov} shipping to {c} taxes",
            f"{prov} de minimis {c}",
        ]
    elif prov and cat:
        candidates += [
            f"{prov} {cat} import duty",
            f"{prov} {cat} customs fees",
            f"does {prov} charge import tax on {cat}",
            f"buying {cat} from {prov}",
            f"{prov} {cat} VAT",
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
            f"{cat} VAT {c}",
            f"how much is duty on {cat} in {c}",
            f"{c} customs {cat}",
            f"{cat} de minimis {c}",
            f"import tax on {cat} in {c}",
        ]
    elif c:
        candidates += [
            f"import duty {c}",
            f"{c} customs charges",
            f"how much is import tax in {c}",
            f"{c} de minimis threshold",
            f"{c} landed cost calculator",
        ]
    elif cat:
        candidates += [
            f"{cat} import duty",
            f"{cat} VAT",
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


# ── SERP research (agent call) ───────────────────────────────────────────────

_FORMATS = ("guide", "list", "tutorial", "comparison", "news")
_WC_MIN, _WC_MAX, _WC_DEFAULT = 900, 1800, 1200
_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def _subject_line(country: str, category: str, provider: str) -> str:
    """One sentence describing the article's subject from the axes that are set.

    Built by composition rather than a format string with holes so a missing
    axis never leaves the model reading "importing  into " — a prompt artefact
    that reliably degrades a weak model's output.
    """
    goods = f"{category} " if category else "goods "
    where = f"into {country} " if country else ""
    via = f"bought from {provider} " if provider else ""
    return f"This is about importing {goods}{via}{where}(customs duty, VAT, taxes)."


def _research_prompt(keyword: str, country: str, category: str, provider: str = "") -> str:
    """The tight research instruction — search, then return a small JSON."""
    return f"""You are doing SEO research for one blog article.

Topic: {keyword}
{_subject_line(country, category, provider)}

1. Search the web for the top-ranking pages on this topic.
2. Look at how they are structured and what questions people ask.

Return ONLY a JSON object in a ```json fenced block with exactly these keys:
{{
  "format": "one of: guide, list, tutorial, comparison, news",
  "word_count_target": <integer, the typical length of the top results, 900-1800>,
  "h2_topics": [<5-8 short H2 section titles the article should cover, as strings>],
  "paa_questions": [<5-8 real questions people ask about this, as strings>]
}}
Do not add any commentary before or after the JSON block."""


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
    )


def _coerce(obj: dict, keyword: str, country: str, category: str, provider: str = "") -> ResearchResult:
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
        h2 = _fallback(keyword, country, category, provider).h2_topics

    return ResearchResult(
        format=fmt,
        word_count_target=wc,
        h2_topics=h2[:8],
        paa_questions=paa[:8],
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

    messages = [{"role": "user", "content": _research_prompt(keyword, c, cat, prov)}]
    try:
        text = openclaw.chat(cfg, messages)
    except openclaw.OpenClawError:
        return _fallback(keyword, c, cat, prov), True

    obj = _extract_json(text)
    if obj is None:
        return _fallback(keyword, c, cat, prov), True

    return _coerce(obj, keyword, c, cat, prov), False
