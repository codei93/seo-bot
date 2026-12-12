"""Provider-agnostic LLM client with an ordered fallback chain.

Every backend the bot can use — the OpenClaw agent gateway, DeepSeek, Gemini's
OpenAI-compatible endpoint, OpenRouter, Groq, a local Ollama — speaks the same
OpenAI chat-completions protocol. So this module has one code path and the
providers are pure configuration (see `config.ProviderConfig`).

`chat()` takes a pipeline *stage* (``"research"`` or ``"write"``) and tries that
stage's chain in order:

- **Transient failures** (timeouts, network errors, HTTP 429/5xx, empty or
  malformed completions) are retried on the same provider with exponential
  backoff, honouring a numeric ``Retry-After`` header.
- **Permanent failures** (bad key, HTTP 4xx such as a token-limit 413) skip
  straight to the next provider — retrying cannot help.
- **The research stage only uses search-capable providers.** A plain model asked
  to "search the web" would invent SERP details, so providers without
  ``supports_search`` are skipped there; with none left, `LLMError` is raised and
  `research_serp` falls back to its deterministic template.

If every provider in the chain fails, `LLMError` names each one and why.
Token usage is tallied per provider so a run can report what it spent.
"""

from __future__ import annotations

import re
import time

import requests

from config import Config, ProviderConfig

# Upper bound on how long we will honour a server-supplied Retry-After.
_MAX_RETRY_AFTER = 30.0

# Reasoning models sometimes inline their scratchpad; it is never part of the answer.
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

_STAGES = ("research", "write")


class LLMError(RuntimeError):
    """Raised when no provider in a stage's chain could produce a completion."""


class _ProviderFailure(Exception):
    """One provider gave up (after retries, or immediately on a permanent error)."""


# ── Usage tracking ──────────────────────────────────────────────────────────

_USAGE: dict[str, dict[str, int]] = {}


def reset_usage() -> None:
    """Clear the per-provider usage tally (call at the start of a run)."""
    _USAGE.clear()


def _record_usage(provider: ProviderConfig, body: dict) -> None:
    """Add one successful call (and its token counts, when reported) to the tally."""
    usage = body.get("usage") if isinstance(body, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    row = _USAGE.setdefault(provider.name, {"calls": 0, "prompt": 0, "completion": 0})
    row["calls"] += 1
    row["prompt"] += int(usage.get("prompt_tokens") or 0)
    row["completion"] += int(usage.get("completion_tokens") or 0)


def usage_summary() -> str:
    """Human-readable per-provider usage for the end of a run ('' if nothing ran)."""
    if not _USAGE:
        return ""
    lines = ["LLM usage:"]
    for name, row in _USAGE.items():
        lines.append(
            f"  {name}: {row['calls']} call(s), "
            f"{row['prompt']:,} in / {row['completion']:,} out tokens"
        )
    return "\n".join(lines)


# ── Public API ──────────────────────────────────────────────────────────────


def chat(
    cfg: Config,
    messages: list[dict],
    *,
    stage: str = "write",
    retries: int = 1,
    backoff: float = 2.0,
) -> str:
    """Run one completion for *stage* and return the assistant's text.

    *messages* is the standard OpenAI chat array. Tries each provider in the
    stage's chain until one answers; raises `LLMError` if all fail.
    """
    if stage not in _STAGES:
        raise ValueError(f"Unknown LLM stage {stage!r}; expected one of {_STAGES}.")

    chain = cfg.llm_research_chain if stage == "research" else cfg.llm_write_chain
    by_name = {p.name: p for p in cfg.llm_providers}

    failures: list[str] = []
    candidates: list[ProviderConfig] = []
    for name in chain:
        provider = by_name.get(name)
        if provider is None:
            failures.append(f"{name}: not defined (add it to LLM_PROVIDERS)")
        elif stage == "research" and not provider.supports_search:
            failures.append(f"{name}: skipped, cannot run web_search")
        else:
            candidates.append(provider)

    for i, provider in enumerate(candidates):
        try:
            text = _call_provider(provider, messages, retries=retries, backoff=backoff)
        except _ProviderFailure as err:
            failures.append(f"{provider.name}: {err}")
            if i + 1 < len(candidates):
                print(
                    f"    ! llm {provider.name} failed ({err}); "
                    f"trying {candidates[i + 1].name}"
                )
            continue
        if i > 0:  # an earlier provider in the chain was tried and failed
            print(f"    · llm {stage}: answered by {provider.name} (fallback)")
        return text

    raise LLMError(
        f"No LLM provider could complete the {stage} stage — " + "; ".join(failures)
    )


# ── One provider ────────────────────────────────────────────────────────────


def _call_provider(
    provider: ProviderConfig, messages: list[dict], *, retries: int, backoff: float
) -> str:
    """Call one provider, retrying transient errors; raise `_ProviderFailure` if it gives up."""
    if not provider.base_url:
        raise _ProviderFailure(
            f"missing base URL (set LLM_{provider.name.upper()}_BASE_URL)"
        )
    if provider.kind == "openclaw":
        if not provider.api_key:
            raise _ProviderFailure("OPENCLAW_GATEWAY_TOKEN is not set")
    elif not provider.model:
        raise _ProviderFailure(f"missing model (set LLM_{provider.name.upper()}_MODEL)")

    url = f"{provider.base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"

    if provider.kind == "openclaw":
        # The gateway routes "openclaw" to its default agent; the header pins the model.
        headers["x-openclaw-model"] = provider.model
        payload: dict = {"model": "openclaw", "messages": messages}
    else:
        payload = {"model": provider.model, "messages": messages}
        if provider.max_tokens:
            payload["max_tokens"] = provider.max_tokens

    last = "unknown error"
    for attempt in range(retries + 1):
        resp: requests.Response | None = None
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=provider.timeout)
        except requests.RequestException as err:
            last = f"network error ({err.__class__.__name__})"
        else:
            status = resp.status_code
            if status in (401, 403):
                raise _ProviderFailure(f"auth rejected (HTTP {status}); check the API key")
            if status == 429 or status >= 500:
                last = f"HTTP {status}"
            elif status >= 400:
                raise _ProviderFailure(f"HTTP {status}: {_snippet(resp)}")
            else:
                try:
                    body = resp.json()
                    text = _extract_text(body)
                except (ValueError, KeyError, IndexError, TypeError) as err:
                    last = f"bad response ({err})"
                else:
                    _record_usage(provider, body)
                    return text

        if attempt < retries:
            time.sleep(_retry_delay(resp, attempt, backoff))

    raise _ProviderFailure(f"{last} after {retries + 1} attempt(s)")


def _retry_delay(resp: requests.Response | None, attempt: int, backoff: float) -> float:
    """Seconds to wait before the next attempt: Retry-After if numeric, else exponential."""
    if resp is not None:
        header = (resp.headers or {}).get("Retry-After")
        if header:
            try:
                return min(max(float(header), 0.0), _MAX_RETRY_AFTER)
            except ValueError:
                pass
    return backoff * (2**attempt)


def _snippet(resp: requests.Response) -> str:
    """First 200 chars of an error body, whitespace-collapsed, for the failure message."""
    return " ".join((resp.text or "").split())[:200] or "(empty body)"


def _extract_text(body: dict) -> str:
    """Pull the assistant text out of a chat-completions body.

    Accepts a string or a list of ``{"text": ...}`` parts, strips any inline
    ``<think>`` scratchpad, and raises `ValueError` on anything unusable (an
    empty completion counts — it is retried like any other transient failure).
    """
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as err:
        raise ValueError("unexpected response shape") from err

    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str):
        raise ValueError("completion content is not text")

    content = _THINK_BLOCK.sub("", content).strip()
    if not content:
        raise ValueError("empty completion")
    return content
