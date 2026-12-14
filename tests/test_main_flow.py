"""End-to-end test of `main()` for a site other than DutyPricing.

A throwaway "acme" site is built in a temp `sites/` folder (profile, data.json,
references). The model, the cover-image lookup and the site's API are mocked, so
this runs the real pipeline wiring — site resolution, facts, prompts, links,
publishing — and proves that nothing is hardwired to DutyPricing:

- the prompt carries the site's own name and tool, not DutyPricing's;
- the post is POSTed to the site's endpoint with the right scope and token;
- `--dry-run` sends nothing, and a missing token fails before any model call.
"""

import json
import shutil

import pytest

import main as main_mod
from app import publish as publish_mod
from app import sites as sites_mod
from app.clients import llm
from helpers import FIXTURES, sample_raw

_DRAFT = {
    "title": "Import Duty on Electronics in Kenya",
    "meta_description": "How duty and VAT apply to electronics imports into Kenya.",
    "content": "## Intro\n\nElectronics imports into Kenya attract duty plus VAT.",
    "category": "Electronics",
    "image_query": "kenya electronics",
    "tldr": "Electronics imports into Kenya attract duty plus VAT.",
    "keyword_cluster": ["a", "b", "c", "d"],
    "faqs": [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)],
}


class _Resp:
    status_code = 201
    text = ""
    headers: dict = {}

    def json(self):
        return {"id": "42", "url": "https://acme.test/blog/import-duty-on-electronics-in-kenya"}


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Build the acme site, mock the outside world, and return the recorders."""
    root = tmp_path / "sites"
    folder = root / "acme"
    folder.mkdir(parents=True)
    shutil.copytree(FIXTURES / "references", folder / "references")
    (folder / "site.json").write_text(json.dumps({
        "id": "acme",
        "name": "Acme",
        "author": "Acme Team",
        "base_url": "https://acme.test",
        "intro": "You are the content writer for Acme, an anvil price estimator.",
        "topic_scope": "You write ONLY about anvils and the taxes on them.",
        "cta": "the Acme estimator",
        "image_fallbacks": ["anvil forge"],
        "links": {"pages": {"country": {"path": "/c/{key}", "anchor": "{name} anvils"}}},
        "api": {"url": "https://acme.test/api/posts"},
    }))
    raw = sample_raw()
    raw["site"] = "acme"
    raw["generated_at"] = "2099-01-01T00:00:00+00:00"   # never stale
    for post in raw["posts"]:                            # acme's own post URLs
        post["url"] = post["url"].replace("https://dutypricing.com/en", "https://acme.test")
    (folder / "data.json").write_text(json.dumps(raw))

    monkeypatch.setattr(sites_mod, "SITES_DIR", root)
    monkeypatch.setenv("ACME_API_TOKEN", "acme-token")
    monkeypatch.delenv("ACME_API_URL", raising=False)

    rec = {"prompts": [], "posts": [], "llm_calls": 0}

    def _chat(cfg, messages, **kw):
        rec["llm_calls"] += 1
        if kw.get("stage") == "research":
            raise llm.LLMError("no search in tests")   # exercises the template fallback
        rec["prompts"].append(messages[0]["content"])
        return json.dumps(_DRAFT)

    def _post(url, json=None, headers=None, timeout=None):
        rec["posts"].append({"url": url, "json": json, "headers": headers})
        return _Resp()

    monkeypatch.setattr(llm, "chat", _chat)
    monkeypatch.setattr(main_mod.unsplash, "fetch_cover", lambda cfg, *q: "https://img.test/c.jpg")
    monkeypatch.setattr(publish_mod.requests, "post", _post)
    return rec


_ARGS = ["--keyword", "Kenya electronics duty", "--country", "KE", "--category", "electronics"]


def test_a_post_for_another_site_flows_through_to_its_endpoint(run, capsys):
    assert main_mod.main(_ARGS) == 0   # --site omitted: acme is the only site

    assert len(run["posts"]) == 1
    sent = run["posts"][0]
    assert sent["url"] == "https://acme.test/api/posts"
    assert sent["headers"]["Authorization"] == "Bearer acme-token"
    body = sent["json"]
    assert body["scope"] == {"country": "ke", "category": "electronics"}
    assert body["author"] == "Acme Team"
    assert body["cover_image_url"] == "https://img.test/c.jpg"
    assert body["keyword"] == "Kenya electronics duty"
    assert body["slug"] == "import-duty-on-electronics-in-kenya"
    out = capsys.readouterr().out
    assert "[LIVE] acme" in out and "https://acme.test/blog/import-duty-on-electronics-in-kenya" in out


def test_the_prompt_speaks_for_the_site_not_for_dutypricing(run):
    main_mod.main(_ARGS)
    prompt = run["prompts"][0]
    assert "You are the content writer for Acme, an anvil price estimator." in prompt
    assert "You write ONLY about anvils and the taxes on them." in prompt
    assert "Acme's database" in prompt
    assert "DutyPricing" not in prompt
    # Facts come from the site's own data.json.
    assert "- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy" in prompt
    # Internal links are built from the site's layout and posts.
    assert "https://acme.test/c/ke" in prompt
    assert "https://dutypricing.com" not in prompt


def test_dry_run_sends_nothing_and_needs_no_token(run, monkeypatch):
    monkeypatch.delenv("ACME_API_TOKEN")
    assert main_mod.main([*_ARGS, "--dry-run"]) == 0
    assert run["posts"] == []
    assert run["llm_calls"] > 0


def test_missing_token_fails_before_any_model_call(run, monkeypatch, capsys):
    monkeypatch.delenv("ACME_API_TOKEN")
    assert main_mod.main(_ARGS) == 1
    assert "ACME_API_TOKEN" in capsys.readouterr().out
    assert run["llm_calls"] == 0 and run["posts"] == []


def test_site_flag_selects_the_site_explicitly(run):
    assert main_mod.main(["--site", "acme", *_ARGS]) == 0


def test_unknown_site_is_a_clear_error(run, capsys):
    assert main_mod.main(["--site", "nope", *_ARGS]) == 1
    assert "Unknown site 'nope'" in capsys.readouterr().out


def test_missing_data_file_is_a_clear_error(run, tmp_path, capsys):
    (tmp_path / "sites" / "acme" / "data.json").unlink()
    assert main_mod.main(_ARGS) == 1
    assert "No data file" in capsys.readouterr().out
    assert run["llm_calls"] == 0


def test_duplicate_post_is_reported_but_not_an_error(run, monkeypatch):
    class _Dup(_Resp):
        status_code = 409

    monkeypatch.setattr(publish_mod.requests, "post", lambda *a, **k: _Dup())
    assert main_mod.main(_ARGS) == 0


def test_rejected_api_response_is_an_error(run, monkeypatch):
    class _Bad(_Resp):
        status_code = 422
        text = "bad scope"

    monkeypatch.setattr(publish_mod.requests, "post", lambda *a, **k: _Bad())
    assert main_mod.main(_ARGS) == 1


def test_unknown_country_skips_the_keyword(run, capsys):
    assert main_mod.main(["--keyword", "x", "--country", "Atlantis"]) == 1
    out = capsys.readouterr().out
    assert "unknown/inactive country" in out and run["llm_calls"] == 0


def test_a_keyword_is_required(run, capsys):
    assert main_mod.main([]) == 1
    assert "at least one --keyword" in capsys.readouterr().out


def test_stale_data_prints_a_warning_but_still_runs(run, tmp_path, capsys):
    path = tmp_path / "sites" / "acme" / "data.json"
    raw = json.loads(path.read_text())
    raw["generated_at"] = "2020-01-01T00:00:00+00:00"
    path.write_text(json.dumps(raw))
    assert main_mod.main(_ARGS) == 0
    assert "days old" in capsys.readouterr().out
