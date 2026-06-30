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
from ..models import Country, ResearchResult

# ── Cluster (pure Python) ────────────────────────────────────────────────────


def build_cluster(keyword: str, country: Country, category: str) -> list[str]:
    """Build a 4–6 phrase same-intent keyword cluster.

    Seeds templated variants from the country/category, dedupes against the
    primary, and always returns the primary first. Deterministic and offline.
    """
    c = country.name
    cat = category
    candidates = [
        keyword,
        f"{cat} import duty {c}",
        f"{cat} VAT {c}",
        f"how much is duty on {cat} in {c}",
        f"{c} customs {cat}",
        f"{cat} de minimis {c}",
        f"import tax on {cat} in {c}",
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


def _research_prompt(keyword: str, country: str, category: str) -> str:
    """The tight research instruction — search, then return a small JSON."""
    return f"""You are doing SEO research for one blog article.

Topic: {keyword}
This is about importing {category} into {country} (customs duty, VAT, taxes).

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


def _fallback(keyword: str, country: str, category: str) -> ResearchResult:
    """Deterministic research result when the agent/search fails.

    Templated H2s and an empty PAA list — enough for the writer to produce a
    structured article grounded in the DB rates even with no search.
    """
    return ResearchResult(
        format="guide",
        word_count_target=_WC_DEFAULT,
        h2_topics=(
            f"How much is import duty on {category} in {country}?",
            f"What taxes apply to {category} imports",
            "How the landed cost is calculated",
            f"De-minimis and thresholds in {country}",
            "A worked landed-cost example",
            "How to reduce surprises at customs",
        ),
        paa_questions=(),
    )


def _coerce(obj: dict, keyword: str, country: str, category: str) -> ResearchResult:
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
        h2 = _fallback(keyword, country, category).h2_topics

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


def research_serp(cfg: Config, keyword: str, country: Country, category: str) -> tuple[ResearchResult, bool]:
    """Research the SERP for one article via the web_search agent.

    Returns ``(result, used_fallback)`` — `used_fallback` is True when the agent
    errored or returned unparseable output and the deterministic template was
    used instead, so the caller can surface it in the progress trace.
    """
    messages = [{"role": "user", "content": _research_prompt(keyword, country.name, category)}]
    try:
        text = openclaw.chat(cfg, messages)
    except openclaw.OpenClawError:
        return _fallback(keyword, country.name, category), True

    obj = _extract_json(text)
    if obj is None:
        return _fallback(keyword, country.name, category), True

    return _coerce(obj, keyword, country.name, category), False
