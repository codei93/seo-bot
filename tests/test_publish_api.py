"""Offline tests for publishing through a site's API (`app/publish.py`).

`requests.post` and `time.sleep` are monkeypatched, so these pin the wire
contract — headers, body, and how every response code is interpreted — without
a network.
"""

import pytest
import requests

from app import publish as publish_mod
from app.models import Category, Country, Draft
from app.publish import idempotency_key, publish_draft
from helpers import make_site

_SITE = make_site()
_KE = Country(id="ke", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=0)
_CATS = [Category(id="electronics", name="Electronics", slug="electronics")]
_DRAFT = Draft(
    title="Import Duty on Electronics in Kenya",
    meta_description="A guide.",
    content="Body.",
    category="Electronics",
    image_query="q",
    tldr="Duty plus VAT.",
    faqs=({"question": "Q?", "answer": "A."},),
)


class _Resp:
    def __init__(self, status=201, body=None, text="", headers=None):
        self.status_code = status
        self._body = body
        self.text = text
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("DUTYPRICING_API_URL", raising=False)
    monkeypatch.setattr(publish_mod.time, "sleep", lambda s: None)


def _script(monkeypatch, responses):
    calls: list[dict] = []
    queue = list(responses)

    def _post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(publish_mod.requests, "post", _post)
    return calls


def _publish(**kw):
    return publish_draft(_SITE, _DRAFT, _KE, _CATS, "https://img", keyword="kenya electronics duty", **kw)


# ── Wire contract ────────────────────────────────────────────────────────────


def test_request_goes_to_the_sites_endpoint_with_auth_and_idempotency(monkeypatch):
    calls = _script(monkeypatch, [_Resp(201, {"url": "https://dutypricing.com/en/blog/x"})])
    result = _publish(secondary_keywords=("a", "b"))
    call = calls[0]
    assert call["url"] == "https://dutypricing.test/api/blog-posts"
    assert call["headers"]["Authorization"] == "Bearer tok-123"
    assert call["headers"]["Idempotency-Key"] == idempotency_key("dutypricing", "kenya electronics duty")
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["timeout"] > 0
    body = call["json"]
    assert body["slug"] == "import-duty-on-electronics-in-kenya"
    assert body["scope"] == {"country": "ke", "category": "electronics"}
    assert body["keyword"] == "kenya electronics duty"
    assert body["secondary_keywords"] == ["a", "b"]
    assert body["cover_image_url"] == "https://img"
    assert body["author"] == "DutyBridge"
    assert body["content"].startswith("> **Quick answer:**")
    assert "kenya electronics duty — duty plus VAT." in body["content"]
    assert "is_published" not in body
    assert result.status == "created"
    assert result.url == "https://dutypricing.com/en/blog/x"


def test_published_flag_is_sent_when_requested(monkeypatch):
    calls = _script(monkeypatch, [_Resp(201, {})])
    _publish(published=True)
    assert calls[0]["json"]["is_published"] is True


def test_api_url_env_override_is_used(monkeypatch):
    monkeypatch.setenv("DUTYPRICING_API_URL", "http://localhost:3000/api/blog-posts/")
    calls = _script(monkeypatch, [_Resp(201, {})])
    _publish()
    assert calls[0]["url"] == "http://localhost:3000/api/blog-posts"


def test_dry_run_sends_nothing(monkeypatch):
    calls = _script(monkeypatch, [])
    result = _publish(dry_run=True)
    assert result.status == "created" and "dry-run" in result.detail
    assert calls == []


def test_dry_run_needs_no_credentials(monkeypatch):
    calls = _script(monkeypatch, [])
    result = publish_draft(
        make_site(api_token=""), _DRAFT, _KE, _CATS, "https://img",
        keyword="kenya electronics duty", dry_run=True,
    )
    assert result.status == "created"
    assert calls == []


# ── Response handling ────────────────────────────────────────────────────────


def test_200_is_accepted_too_and_url_is_optional(monkeypatch):
    _script(monkeypatch, [_Resp(200, None)])  # no JSON body at all
    result = _publish()
    assert result.status == "created" and result.url == ""


def test_409_is_a_skip_not_an_error(monkeypatch):
    _script(monkeypatch, [_Resp(409, {"error": "exists"})])
    result = _publish()
    assert result.status == "skipped-duplicate"
    assert "DutyPricing already has a post" in result.detail


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failure_names_the_site_row_and_does_not_retry(monkeypatch, status):
    calls = _script(monkeypatch, [_Resp(status)])
    result = _publish()
    assert result.status == "failed"
    assert "api_token" in result.detail and "DutyPricing" in result.detail
    assert len(calls) == 1


def test_validation_error_is_permanent_and_shows_the_body(monkeypatch):
    calls = _script(monkeypatch, [_Resp(422, text='{"error":  "scope.country unknown"}')])
    result = _publish()
    assert result.status == "failed"
    assert "HTTP 422" in result.detail and "scope.country unknown" in result.detail
    assert len(calls) == 1


def test_server_errors_are_retried_then_succeed(monkeypatch):
    calls = _script(monkeypatch, [_Resp(503), _Resp(500), _Resp(201, {"url": "u"})])
    result = _publish()
    assert result.status == "created" and len(calls) == 3


def test_persistent_server_errors_fail_after_the_retries(monkeypatch):
    calls = _script(monkeypatch, [_Resp(502)] * 3)
    result = _publish()
    assert result.status == "failed" and "HTTP 502 after 3 attempt(s)" in result.detail
    assert len(calls) == 3


def test_network_errors_are_retried(monkeypatch):
    calls = _script(monkeypatch, [requests.ConnectionError("boom"), _Resp(201, {})])
    assert _publish().status == "created" and len(calls) == 2


def test_rate_limit_is_transient(monkeypatch):
    _script(monkeypatch, [_Resp(429), _Resp(201, {})])
    assert _publish().status == "created"


def test_backoff_doubles(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(publish_mod.time, "sleep", sleeps.append)
    _script(monkeypatch, [_Resp(500)] * 3)
    _publish(backoff=2.0)
    assert sleeps == [2.0, 4.0]


# ── Configuration problems fail before any request ───────────────────────────


def test_missing_token_fails_cleanly_and_ignores_legacy_env(monkeypatch):
    monkeypatch.setenv("DUTYPRICING_API_TOKEN", "env-token-must-be-ignored")
    calls = _script(monkeypatch, [])
    result = publish_draft(
        make_site(api_token=""), _DRAFT, _KE, _CATS, "https://img",
        keyword="kenya electronics duty",
    )
    assert result.status == "failed" and "api_token" in result.detail
    assert calls == []


def test_missing_url_fails_cleanly_without_a_request(monkeypatch):
    site = make_site(api_url="")
    calls = _script(monkeypatch, [])
    result = publish_draft(site, _DRAFT, _KE, _CATS, None, keyword="k")
    assert result.status == "failed" and "api_url" in result.detail
    assert calls == []


# ── Idempotency key ──────────────────────────────────────────────────────────


def test_idempotency_key_is_stable_and_normalised():
    a = idempotency_key("dutypricing", "Kenya Import Duty")
    assert a == idempotency_key("dutypricing", "  kenya   import duty ")
    assert len(a) == 32


def test_idempotency_key_differs_by_site_and_keyword():
    base = idempotency_key("dutypricing", "kenya import duty")
    assert base != idempotency_key("othersite", "kenya import duty")
    assert base != idempotency_key("dutypricing", "nigeria import duty")
