"""OpenClaw gateway client.

Talks to the gateway's OpenAI-compatible endpoint, `POST /v1/chat/completions`,
which runs a full *agent* turn (tools enabled) rather than a raw completion.
That distinction is the whole point: the agent path gives the model the
`web_search` tool, so it can look up current import-duty keywords/trends before
writing.

`model: "openclaw"` routes to the configured default agent; the
`x-openclaw-model` header pins the backend model.
"""

from __future__ import annotations

import requests

from config import Config


class OpenClawError(RuntimeError):
    """Raised when the gateway is unreachable or returns a non-200 response."""


def chat(cfg: Config, messages: list[dict], *, retries: int = 1) -> str:
    """Run one agent turn and return the assistant's text.

    `messages` is the standard OpenAI chat array (system + user). The agent may
    transparently call `web_search` mid-turn; we only see the final text.

    Robustness: a single retry on network/5xx errors (cold starts and
    transient gateway hiccups are common); auth (401) and rate-limit (429)
    failures are surfaced immediately with a clear message since retrying won't
    help.
    """
    cfg.require("openclaw_url", "openclaw_token")
    url = f"{cfg.openclaw_url}/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg.openclaw_token}",
        "Content-Type": "application/json",
        "x-openclaw-model": cfg.openclaw_model,
    }
    payload = {"model": "openclaw", "messages": messages}

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.post(
                url, json=payload, headers=headers, timeout=cfg.openclaw_timeout
            )
            if resp.status_code in (401, 403):
                raise OpenClawError(
                    f"OpenClaw rejected auth ({resp.status_code}). Check "
                    "OPENCLAW_GATEWAY_TOKEN matches gateway.auth.token."
                )
            if resp.status_code == 429:
                raise OpenClawError("OpenClaw rate-limited the request (429).")
            resp.raise_for_status()
            return _extract_text(resp.json())
        except OpenClawError:
            raise
        except (requests.RequestException, ValueError, KeyError) as err:
            last_err = err
            continue

    raise OpenClawError(
        f"OpenClaw request to {url} failed after {retries + 1} attempt(s). "
        f"Is the gateway running with the chatCompletions endpoint enabled? "
        f"Last error: {last_err}"
    )


def _extract_text(body: dict) -> str:
    """Pull the assistant message text out of a chat-completions response."""
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as err:
        raise OpenClawError(f"Unexpected response shape from OpenClaw: {body}") from err
    if not isinstance(content, str) or not content.strip():
        raise OpenClawError("OpenClaw returned an empty completion.")
    return content
