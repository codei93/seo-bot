# Model Provider Options

The OpenClaw agent path sends ~127K tokens per turn (system prompt + tool definitions + workspace overhead). This exceeds Groq's free tier limit (6K TPM) on `llama-3.1-8b-instant`.

## Option A — Upgrade Groq to paid tier

| Factor | Detail |
|--------|--------|
| Speed | <1s inference, LPU hardware |
| Quality | 8B (same as original plan) |
| Cost | Paid (varies by usage) |
| Setup | Already configured — just upgrade at console.groq.com |
| Data | Leaves your machine (remote) |

**Action:** Upgrade at https://console.groq.com/settings/billing. No code/config changes needed.

---

## Option B — Google Gemini API (free tier)

| Factor | Detail |
|--------|--------|
| Speed | Fast (Google TPUs) |
| Quality | Gemini 2.0 Flash — excellent, 1M context |
| Cost | Free tier: 60 req/min, 1M tokens |
| Setup | Get API key from aistudio.google.com, configure OpenClaw provider |
| Data | Leaves your machine (remote) |

**OpenClaw support:** Google Gemini is a built-in provider (`google-generative-ai` api type). Config would look like:

```json
{
  "env": { "GEMINI_API_KEY": "..." },
  "agents": {
    "defaults": {
      "model": { "primary": "gemini/gemini-2.0-flash" }
    }
  }
}
```

---

## Option C — Local 3B model (Ollama, CPU)

| Factor | Detail |
|--------|--------|
| Speed | 30-60s per turn (CPU, ~2GB model) |
| Quality | 3B — adequate but worse prose/JSON than 8B |
| Cost | Free |
| Setup | `ollama pull qwen2.5:3b` (or `llama3.2:3b`), update config |
| Data | Stays local |

**Recommended model:** `qwen2.5:3b` (~1.9 GB) — best structured output / JSON compliance among 3B models.

---

## Option D — Restructure bot to bypass agent path

Split the agent turn into two separate calls:
1. A lightweight web search (e.g., DuckDuckGo via Python `duckduckgo_search` library)
2. A raw model completion (small context, no agent overhead)

**Trade-off:** Loses the agent's tool orchestration. Web search results must be manually injected into the model prompt. More code to write/maintain, but drastically smaller token usage per call.

---

## Current state (as of 2026-06-22)

- OpenClaw gateway running on port 18789 (Groq plugin installed + configured)
- `GROQ_API_KEY` set in `~/.openclaw/openclaw.json`
- `agents.defaults.model` = `groq/llama-3.1-8b-instant`
- `seo-bot/.env`: `OPENCLAW_MODEL=groq/llama-3.1-8b-instant`, `OPENCLAW_TIMEOUT=60`
- Ollama provider still present (unused by bot)
- Smoke test failed: 413 TPM limit exceeded (127K requested vs 6K limit)
- Bot dry run never attempted
