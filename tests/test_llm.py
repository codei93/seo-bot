"""Offline tests for the LLM provider chain (`app/clients/llm.py` + config parsing).

No network: `requests.post` and `time.sleep` are monkeypatched. They pin the
behaviours that matter for cost and reliability:

1. With no LLM_* settings the bot behaves as before — OpenClaw only.
2. Transient errors retry with backoff on the same provider, then fall through.
3. Permanent errors (bad key, token-limit 4xx) skip to the next provider at once.
4. The research stage never uses a provider that cannot run web_search.
5. When everything fails, the error names every provider and why.
"""

import pytest
import requests

import config as config_mod
from app.clients import llm
from config import Config, ProviderConfig

_MSGS = [{"role": "user", "content": "hi"}]


# ── Helpers ──────────────────────────────────────────────────────────────────


class _Resp:
    """Minimal stand-in for `requests.Response`."""

    def __init__(self, status=200, body=None, text="", headers=None):
        self.status_code = status
        self._body = body
        self.text = text
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _ok(text="hello", prompt=10, completion=20):
    return _Resp(
        200,
        {
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
        },
    )


def _provider(name, *, kind="openai", search=False, key="k", model="m", base="https://x/v1", max_tokens=6000):
    return ProviderConfig(
        name=name, kind=kind, base_url=base, api_key=key, model=model,
        timeout=5, max_tokens=max_tokens, supports_search=search,
    )


def _cfg(providers, *, write=None, research=None):
    names = tuple(p.name for p in providers)
    return Config(
        supabase_url="", supabase_service_key="", openclaw_url="", openclaw_token="",
        openclaw_model="", openclaw_timeout=1, unsplash_key="", site_url="",
        revalidation_token="", posts_per_run=1, post_author="x",
        llm_providers=tuple(providers),
        llm_write_chain=write or names,
        llm_research_chain=research or names,
    )


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """No real sleeping, and a clean usage tally per test."""
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    llm.reset_usage()
    yield
    llm.reset_usage()


def _script(monkeypatch, responses):
    """Make `requests.post` return/raise *responses* in order; return the call log."""
    calls: list[dict] = []
    queue = list(responses)

    def _post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers})
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(llm.requests, "post", _post)
    return calls


# ── Config parsing ───────────────────────────────────────────────────────────

_LLM_ENV = [
    "LLM_PROVIDERS", "LLM_CHAIN", "LLM_RESEARCH_CHAIN", "LLM_WRITE_CHAIN", "LLM_TIMEOUT",
    "LLM_DEEPSEEK_BASE_URL", "LLM_DEEPSEEK_API_KEY", "LLM_DEEPSEEK_MODEL",
    "LLM_DEEPSEEK_TIMEOUT", "LLM_DEEPSEEK_MAX_TOKENS", "LLM_DEEPSEEK_SEARCH",
    "LLM_OPEN_ROUTER_BASE_URL", "LLM_OPEN_ROUTER_MODEL", "LLM_OPEN_ROUTER_API_KEY",
]


@pytest.fixture
def clean_env(monkeypatch):
    for key in _LLM_ENV:
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def test_default_config_is_openclaw_only(clean_env):
    cfg = Config.load()
    assert [p.name for p in cfg.llm_providers] == ["openclaw"]
    assert cfg.llm_write_chain == ("openclaw",)
    assert cfg.llm_research_chain == ("openclaw",)
    oc = cfg.llm_providers[0]
    assert oc.kind == "openclaw" and oc.supports_search is True
    assert oc.base_url == f"{cfg.openclaw_url}/v1"
    assert oc.max_tokens is None  # never sent to the gateway, as before


def test_custom_providers_and_chains_parse(clean_env):
    clean_env.setenv("LLM_PROVIDERS", "deepseek, open-router")
    clean_env.setenv("LLM_DEEPSEEK_BASE_URL", "https://api.deepseek.com/")
    clean_env.setenv("LLM_DEEPSEEK_API_KEY", "sk-1")
    clean_env.setenv("LLM_DEEPSEEK_MODEL", "deepseek-chat")
    clean_env.setenv("LLM_OPEN_ROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    clean_env.setenv("LLM_OPEN_ROUTER_MODEL", "some/free-model:free")
    clean_env.setenv("LLM_WRITE_CHAIN", "DeepSeek,open-router,openclaw")
    clean_env.setenv("LLM_RESEARCH_CHAIN", "openclaw")
    cfg = Config.load()

    assert [p.name for p in cfg.llm_providers] == ["openclaw", "deepseek", "open-router"]
    ds = next(p for p in cfg.llm_providers if p.name == "deepseek")
    assert ds.base_url == "https://api.deepseek.com"  # trailing slash trimmed
    assert (ds.kind, ds.model, ds.api_key) == ("openai", "deepseek-chat", "sk-1")
    assert ds.supports_search is False and ds.max_tokens == 6000
    orr = next(p for p in cfg.llm_providers if p.name == "open-router")
    assert orr.model == "some/free-model:free"  # hyphenated name -> OPEN_ROUTER env keys
    assert cfg.llm_write_chain == ("deepseek", "open-router", "openclaw")
    assert cfg.llm_research_chain == ("openclaw",)


def test_llm_chain_is_the_shared_default(clean_env):
    clean_env.setenv("LLM_CHAIN", "openclaw,deepseek")
    cfg = Config.load()
    assert cfg.llm_write_chain == cfg.llm_research_chain == ("openclaw", "deepseek")


def test_provider_overrides_and_bad_ints(clean_env):
    clean_env.setenv("LLM_PROVIDERS", "deepseek")
    clean_env.setenv("LLM_DEEPSEEK_SEARCH", "true")
    clean_env.setenv("LLM_DEEPSEEK_MAX_TOKENS", "not-a-number")
    clean_env.setenv("LLM_DEEPSEEK_TIMEOUT", "45")
    ds = next(p for p in Config.load().llm_providers if p.name == "deepseek")
    assert ds.supports_search is True
    assert ds.max_tokens == 6000  # malformed value falls back to the default
    assert ds.timeout == 45


# ── Request shape ────────────────────────────────────────────────────────────


def test_openai_provider_request_shape(monkeypatch):
    calls = _script(monkeypatch, [_ok("done")])
    cfg = _cfg([_provider("ds", model="deepseek-chat", max_tokens=1234)])
    assert llm.chat(cfg, _MSGS) == "done"
    call = calls[0]
    assert call["url"] == "https://x/v1/chat/completions"
    assert call["json"] == {"model": "deepseek-chat", "messages": _MSGS, "max_tokens": 1234}
    assert call["headers"]["Authorization"] == "Bearer k"
    assert "x-openclaw-model" not in call["headers"]


def test_openclaw_provider_request_shape(monkeypatch):
    calls = _script(monkeypatch, [_ok()])
    cfg = _cfg([_provider("openclaw", kind="openclaw", model="opencode/x", search=True)])
    llm.chat(cfg, _MSGS)
    call = calls[0]
    assert call["json"] == {"model": "openclaw", "messages": _MSGS}  # no max_tokens
    assert call["headers"]["x-openclaw-model"] == "opencode/x"


def test_keyless_provider_sends_no_auth_header(monkeypatch):
    calls = _script(monkeypatch, [_ok()])
    llm.chat(_cfg([_provider("local", key="")]), _MSGS)
    assert "Authorization" not in calls[0]["headers"]


# ── Retry + fallback ─────────────────────────────────────────────────────────


def test_transient_error_retries_same_provider_with_backoff(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    calls = _script(monkeypatch, [_Resp(429), _ok("second try")])
    cfg = _cfg([_provider("a"), _provider("b")])
    assert llm.chat(cfg, _MSGS) == "second try"
    assert len(calls) == 2  # both on provider "a"; "b" never touched
    assert sleeps == [2.0]


def test_retry_after_header_is_honoured_and_capped(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    _script(monkeypatch, [_Resp(429, headers={"Retry-After": "7"}), _ok()])
    llm.chat(_cfg([_provider("a")]), _MSGS)
    _script(monkeypatch, [_Resp(429, headers={"Retry-After": "9999"}), _ok()])
    llm.chat(_cfg([_provider("a")]), _MSGS)
    assert sleeps == [7.0, 30.0]


def test_exhausted_retries_fall_through_to_next_provider(monkeypatch, capsys):
    calls = _script(monkeypatch, [_Resp(500), _Resp(503), _ok("from b")])
    cfg = _cfg([_provider("a", base="https://a/v1"), _provider("b", base="https://b/v1")])
    assert llm.chat(cfg, _MSGS) == "from b"
    assert [c["url"] for c in calls] == [
        "https://a/v1/chat/completions", "https://a/v1/chat/completions",
        "https://b/v1/chat/completions",
    ]
    assert "answered by b" in capsys.readouterr().out


def test_network_error_is_transient(monkeypatch):
    _script(monkeypatch, [requests.ConnectionError("boom"), _ok("recovered")])
    assert llm.chat(_cfg([_provider("a")]), _MSGS) == "recovered"


def test_auth_error_skips_to_next_provider_without_retry(monkeypatch):
    calls = _script(monkeypatch, [_Resp(401), _ok("from b")])
    assert llm.chat(_cfg([_provider("a"), _provider("b")]), _MSGS) == "from b"
    assert len(calls) == 2  # one call to a (no retry), one to b


def test_token_limit_4xx_is_permanent_for_that_provider(monkeypatch):
    calls = _script(monkeypatch, [_Resp(413, text="Request too large for TPM"), _ok("from b")])
    assert llm.chat(_cfg([_provider("a"), _provider("b")]), _MSGS) == "from b"
    assert len(calls) == 2


def test_empty_and_malformed_completions_are_retried(monkeypatch):
    empty = _Resp(200, {"choices": [{"message": {"content": "   "}}]})
    malformed = _Resp(200, {"nope": 1})
    _script(monkeypatch, [empty, malformed, _ok("b ok")])
    assert llm.chat(_cfg([_provider("a"), _provider("b")]), _MSGS) == "b ok"


def test_all_providers_failing_raises_with_every_reason(monkeypatch):
    _script(monkeypatch, [_Resp(401), _Resp(500), _Resp(500)])
    cfg = _cfg([_provider("a"), _provider("b")])
    with pytest.raises(llm.LLMError) as exc:
        llm.chat(cfg, _MSGS)
    msg = str(exc.value)
    assert "a: auth rejected" in msg and "b: HTTP 500" in msg and "write stage" in msg


def test_unknown_chain_name_is_reported_but_does_not_block_the_rest(monkeypatch):
    _script(monkeypatch, [_ok("fine")])
    cfg = _cfg([_provider("a")], write=("ghost", "a"))
    assert llm.chat(cfg, _MSGS) == "fine"
    _script(monkeypatch, [])
    with pytest.raises(llm.LLMError, match="ghost: not defined"):
        llm.chat(_cfg([_provider("a")], write=("ghost",)), _MSGS)


def test_incomplete_provider_config_is_reported_not_called(monkeypatch):
    calls = _script(monkeypatch, [_ok("from b")])
    cfg = _cfg([_provider("a", model=""), _provider("b")])
    assert llm.chat(cfg, _MSGS) == "from b"
    assert len(calls) == 1
    _script(monkeypatch, [])
    with pytest.raises(llm.LLMError, match="OPENCLAW_GATEWAY_TOKEN"):
        llm.chat(_cfg([_provider("openclaw", kind="openclaw", key="", search=True)]), _MSGS)


# ── Stage rules ──────────────────────────────────────────────────────────────


def test_research_stage_skips_providers_without_search(monkeypatch):
    calls = _script(monkeypatch, [_ok("searched")])
    cfg = _cfg(
        [_provider("plain", base="https://plain/v1"), _provider("agent", search=True, base="https://agent/v1")],
        research=("plain", "agent"),
    )
    assert llm.chat(cfg, _MSGS, stage="research") == "searched"
    assert [c["url"] for c in calls] == ["https://agent/v1/chat/completions"]


def test_research_with_no_search_capable_provider_raises(monkeypatch):
    calls = _script(monkeypatch, [])
    cfg = _cfg([_provider("plain")], research=("plain",))
    with pytest.raises(llm.LLMError, match="cannot run web_search"):
        llm.chat(cfg, _MSGS, stage="research")
    assert calls == []  # never called a model that would invent SERP data


def test_write_stage_uses_plain_providers(monkeypatch):
    _script(monkeypatch, [_ok("written")])
    assert llm.chat(_cfg([_provider("plain")]), _MSGS, stage="write") == "written"


def test_unknown_stage_is_rejected():
    with pytest.raises(ValueError):
        llm.chat(_cfg([_provider("a")]), _MSGS, stage="nonsense")


def test_research_failure_falls_back_to_template(monkeypatch):
    """research_serp must degrade to its deterministic template on LLMError."""
    from app.generation import research

    monkeypatch.setattr(
        research.llm, "chat",
        lambda cfg, messages, **kw: (_ for _ in ()).throw(llm.LLMError("down")),
    )
    result, used_fallback = research.research_serp(None, "kw", None, "Electronics")
    assert used_fallback is True
    assert len(result.h2_topics) >= 3


# ── Response cleaning + usage ────────────────────────────────────────────────


def test_think_blocks_are_stripped(monkeypatch):
    _script(monkeypatch, [_ok("<think>plan the answer\nstep 2</think>\n```json\n{}\n```")])
    assert llm.chat(_cfg([_provider("a")]), _MSGS) == "```json\n{}\n```"


def test_content_parts_list_is_joined(monkeypatch):
    body = {"choices": [{"message": {"content": [{"text": "foo"}, {"text": "bar"}]}}]}
    _script(monkeypatch, [_Resp(200, body)])
    assert llm.chat(_cfg([_provider("a")]), _MSGS) == "foobar"


def test_usage_is_tallied_per_provider(monkeypatch):
    _script(monkeypatch, [_ok(prompt=100, completion=50), _ok(prompt=1000, completion=500)])
    cfg = _cfg([_provider("a")])
    llm.chat(cfg, _MSGS)
    llm.chat(cfg, _MSGS)
    summary = llm.usage_summary()
    assert "a: 2 call(s), 1,100 in / 550 out tokens" in summary
    llm.reset_usage()
    assert llm.usage_summary() == ""
