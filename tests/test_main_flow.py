"""End-to-end test of `main()` for a site other than DutyPricing.

A throwaway "acme" site is seeded into a temp, file-backed SQLite database
(the bot's own store — see `app/store.py`) rather than the real production
database, and its facts file is a real temp file on disk. The model, the
cover-image lookup and the site's API are mocked, so this runs the real
pipeline wiring — site resolution, facts, prompts, links, the keyword ledger,
publishing — and proves that nothing is hardwired to DutyPricing:

- the prompt carries the site's own name and tool, not DutyPricing's;
- the post is POSTed to the site's endpoint with the right scope and token;
- `--dry-run` sends nothing, and a missing token fails before any model call.

A file-backed (not in-memory) SQLite database is used deliberately: `main()`
creates its own fresh engine from `DATABASE_URL` on every call (exactly as it
would against a real MySQL server), and an in-memory SQLite database is
private to the single connection that created it — a second engine wouldn't
see the fixture's seeded rows at all. Pointing `DATABASE_URL` at a shared file
makes every engine created during a test see the same data, which is what
actually happens in production.
"""

import json

import pytest

import main as main_mod
from app import ledger as ledger_mod
from app import publish as publish_mod
from app import store
from app.clients import llm
from helpers import fixture_ref_locations, sample_raw

_DRAFT = {
    "title": "How to Calculate Kenya Electronics Duty in 2026",
    "meta_description": (
        "Kenya electronics duty explained: how import duty, VAT, excise and levy "
        "apply to electronics, with a worked landed-cost example for 2026."
    ),
    "content": (
        "## Kenya Electronics Duty\n\n"
        "Kenya electronics duty applies to electronics imports into Kenya along with VAT."
    ),
    "category": "Electronics",
    "image_query": "kenya electronics",
    "tldr": (
        "Kenya electronics duty applies to electronics imports into Kenya, "
        "alongside VAT and levy."
    ),
    "keyword_cluster": ["a", "b", "c", "d"],
    "faqs": [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)],
}


class _Resp:
    status_code = 201
    text = ""
    headers: dict = {}

    def json(self):
        return {
            "id": "42",
            "url": "https://acme.test/blog/how-to-calculate-kenya-electronics-duty-in-2026",
        }


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Seed the acme site in a temp DB + temp facts file, mock the outside
    world, and return the recorders (plus the engine and facts path, for
    tests that need to poke at either directly)."""
    db_url = f"sqlite:///{tmp_path / 'bot.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    engine = store.make_engine(db_url)
    store.ensure_schema(engine)

    data_path = tmp_path / "acme-data.json"
    raw = sample_raw()
    raw["site"] = "acme"
    raw["generated_at"] = "2099-01-01T00:00:00+00:00"   # never stale
    for post in raw["posts"]:                            # acme's own post URLs
        post["url"] = post["url"].replace("https://dutypricing.com/en", "https://acme.test")
    data_path.write_text(json.dumps(raw))

    store.upsert_site(
        engine, "acme",
        name="Acme", author="Acme Team", base_url="https://acme.test",
        intro="You are the content writer for Acme, an anvil price estimator.",
        topic_scope="You write ONLY about anvils and the taxes on them.",
        cta="the Acme estimator",
        image_fallbacks=["anvil forge"],
        links={"pages": {"country": {"path": "/c/{key}", "anchor": "{name} anvils"}}},
        vocab={},
        api_url="https://acme.test/api/posts",
        api_token="acme-token",
        about_file_path=str(data_path),
    )
    for kind, path in fixture_ref_locations().items():
        store.set_reference(engine, "acme", kind, path)

    monkeypatch.delenv("ACME_API_URL", raising=False)

    rec = {"prompts": [], "posts": [], "llm_calls": 0, "engine": engine, "data_path": data_path}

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
    assert body["slug"] == "how-to-calculate-kenya-electronics-duty-in-2026"
    assert "is_published" not in body
    out = capsys.readouterr().out
    assert "[LIVE] acme" in out
    assert "https://acme.test/blog/how-to-calculate-kenya-electronics-duty-in-2026" in out


def test_the_prompt_speaks_for_the_site_not_for_dutypricing(run):
    main_mod.main(_ARGS)
    prompt = run["prompts"][0]
    assert "You are the content writer for Acme, an anvil price estimator." in prompt
    assert "You write ONLY about anvils and the taxes on them." in prompt
    assert "Acme's database" in prompt
    assert "DutyPricing" not in prompt
    # Facts come from the site's own facts file.
    assert "- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy" in prompt
    # Internal links are built from the site's layout and posts.
    assert "https://acme.test/c/ke" in prompt
    assert "https://dutypricing.com" not in prompt


def test_dry_run_sends_nothing_and_needs_no_token(run):
    store.upsert_site(run["engine"], "acme", api_token="")
    assert main_mod.main([*_ARGS, "--dry-run"]) == 0
    assert run["posts"] == []
    assert run["llm_calls"] > 0


def test_missing_token_fails_before_any_model_call(run, monkeypatch, capsys):
    store.upsert_site(run["engine"], "acme", api_token="")
    monkeypatch.setenv("ACME_API_TOKEN", "env-token-must-be-ignored")
    assert main_mod.main(_ARGS) == 1
    assert "api_token" in capsys.readouterr().out
    assert run["llm_calls"] == 0 and run["posts"] == []


def test_site_flag_selects_the_site_explicitly(run):
    assert main_mod.main(["--site", "acme", *_ARGS]) == 0


def test_unknown_site_is_a_clear_error(run, capsys):
    assert main_mod.main(["--site", "nope", *_ARGS]) == 1
    assert "Unknown site 'nope'" in capsys.readouterr().out


def test_missing_facts_file_is_a_clear_error(run, capsys):
    """about_file_path is set but the file it points to is gone."""
    run["data_path"].unlink()
    assert main_mod.main(_ARGS) == 1
    assert "Cannot read" in capsys.readouterr().out
    assert run["llm_calls"] == 0


def test_no_database_url_is_a_clear_error(run, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL")
    assert main_mod.main(_ARGS) == 1
    assert "db_url" in capsys.readouterr().out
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


def test_stale_data_prints_a_warning_but_still_runs(run, capsys):
    raw = json.loads(run["data_path"].read_text())
    raw["generated_at"] = "2020-01-01T00:00:00+00:00"
    run["data_path"].write_text(json.dumps(raw))
    assert main_mod.main(_ARGS) == 0
    assert "days old" in capsys.readouterr().out


# ── Keyword ledger: must run before any generation work ──────────────────────


def test_already_used_keyword_is_rejected_before_any_model_call(run, capsys):
    ledger_mod.load_ledger(run["engine"], "acme").record(
        "Kenya electronics duty", (), "https://acme.test/blog/x", published_at="2026-12-01"
    )
    assert main_mod.main(_ARGS) == 1
    out = capsys.readouterr().out
    assert "REJECTED" in out and "already used as a published post's primary keyword" in out
    assert run["llm_calls"] == 0 and run["posts"] == []


def test_secondary_keyword_collision_also_rejects_with_no_generation(run, capsys):
    ledger_mod.load_ledger(run["engine"], "acme").record(
        "some other post", ["Kenya electronics duty"], "https://acme.test/blog/y",
        published_at="2026-12-01",
    )
    assert main_mod.main(_ARGS) == 1
    out = capsys.readouterr().out
    assert "secondary keyword of 'some other post'" in out
    assert run["llm_calls"] == 0


def test_successful_publish_is_recorded_then_blocks_a_retry(run):
    assert len(ledger_mod.load_ledger(run["engine"], "acme")) == 0

    assert main_mod.main(_ARGS) == 0
    recorded = ledger_mod.load_ledger(run["engine"], "acme")
    assert len(recorded) == 1
    assert recorded.conflicts("Kenya electronics duty")[0].matched.kind == "primary"

    run["llm_calls"] = 0
    assert main_mod.main(_ARGS) == 1  # same keyword again, same run-process
    assert run["llm_calls"] == 0


def test_dry_run_never_records_so_it_never_blocks_a_real_run(run):
    assert main_mod.main([*_ARGS, "--dry-run"]) == 0
    assert main_mod.main(_ARGS) == 0  # real run after a dry-run: not blocked


def test_a_rejected_publish_is_not_recorded_and_can_be_retried(run, monkeypatch):
    class _Bad:
        status_code = 422
        text = "bad"
        headers: dict = {}

        def json(self):
            return {}

    monkeypatch.setattr(publish_mod.requests, "post", lambda *a, **k: _Bad())
    assert main_mod.main(_ARGS) == 1  # publish fails

    monkeypatch.setattr(publish_mod.requests, "post", lambda url, json=None, headers=None, timeout=None: _Resp())
    assert main_mod.main(_ARGS) == 0  # not blocked by the earlier failed attempt


def test_two_keywords_in_one_run_with_overlapping_secondary_conflict_in_run(run):
    """The second target must see the first's keywords (live DB reads, no cache)."""
    args = [
        "--keyword", "Kenya electronics duty", "--country", "KE", "--category", "electronics",
        "--secondary-keywords", "electronics vat kenya",
        "--keyword", "electronics vat kenya", "--country", "KE", "--category", "electronics",
    ]
    assert main_mod.main(args) == 1  # overall: one succeeds, one is rejected
    assert len(run["posts"]) == 1    # only the first target was actually sent


def test_a_ledger_error_during_the_check_is_reported_not_a_crash(run, monkeypatch, capsys):
    """A DB problem surfaces as a per-keyword error, not an unhandled traceback."""
    def _boom(self, keyword, secondary_keywords=()):
        raise ledger_mod.LedgerError("connection lost")

    monkeypatch.setattr(ledger_mod.KeywordLedger, "conflicts", _boom)
    assert main_mod.main(_ARGS) == 1
    assert "ERROR checking the keyword ledger" in capsys.readouterr().out
    assert run["llm_calls"] == 0


# ── Step 4: real competitor research feeding the writer ──────────────────────


def test_successful_research_surfaces_pages_read_and_reaches_the_writer(run, monkeypatch, capsys):
    """A real (non-fallback) research result's gap must reach the writer's prompt
    and pages_read must be visible in the progress trace."""
    research_json = json.dumps({
        "format": "guide", "word_count_target": 1300,
        "h2_topics": ["A", "B", "C", "D"], "paa_questions": ["Q1?"],
        "gap": "The top pages quote a vague duty range; none shows a full worked example.",
        "pages_read": 4,
    })

    def _chat(cfg, messages, **kw):
        run["llm_calls"] += 1
        if kw.get("stage") == "research":
            return f"```json\n{research_json}\n```"
        run["prompts"].append(messages[0]["content"])
        return json.dumps(_DRAFT)

    monkeypatch.setattr(llm, "chat", _chat)
    assert main_mod.main(_ARGS) == 0

    out = capsys.readouterr().out
    assert "4 competitor page(s) read" in out
    assert "fallback" not in out.split("research")[1].split("\n")[0]
    assert "COMPETITIVE EDGE" in run["prompts"][0]
    assert "vague duty range" in run["prompts"][0]


# ── Step 5: quality auto-fix reporting ────────────────────────────────────────


def test_thin_draft_reports_remaining_quality_issues_in_the_trace(run, capsys):
    """The existing short _DRAFT fixture has real issues (too short, no links,
    keyword not in its own opening) — the trace must say so, not claim it's clean."""
    assert main_mod.main(_ARGS) == 0  # quality issues never block the run
    out = capsys.readouterr().out
    assert "quality issue(s) remain" in out
    assert "below the" in out and "floor" in out  # the length issue, printed


def test_clean_draft_shows_quality_checks_clean(run, monkeypatch, capsys):
    links_md = (
        "[home](https://acme.test) [blog](https://acme.test/blog) "
        "[kenya](https://acme.test/c/ke) [KRA](https://www.kra.go.ke) "
        "[WTO](https://www.wto.org) [WCO](https://www.wcoomd.org)"
    )
    lead = f"Kenya electronics duty is covered below. {links_md} "
    content = lead + " ".join(["word"] * 1150)
    clean_draft = dict(_DRAFT, content=content)

    def _chat(cfg, messages, **kw):
        run["llm_calls"] += 1
        if kw.get("stage") == "research":
            raise llm.LLMError("no search in tests")
        return json.dumps(clean_draft)

    monkeypatch.setattr(llm, "chat", _chat)
    assert main_mod.main(_ARGS) == 0

    out = capsys.readouterr().out
    assert "quality checks clean" in out
    # A clean draft costs no extra (fix-round) model calls: 1 research + 1 write.
    assert run["llm_calls"] == 2


# ── Optional supplied editorial title ────────────────────────────────────────


_FORCED_TITLE = "Kenya Electronics Duty Guide for Importers"


def test_title_flag_uses_exact_supplied_title_and_slug(run):
    assert main_mod.main([*_ARGS, "--title", _FORCED_TITLE]) == 0
    body = run["posts"][0]["json"]
    assert body["title"] == _FORCED_TITLE
    assert body["slug"] == "kenya-electronics-duty-guide-for-importers"
    assert _FORCED_TITLE in run["prompts"][0]


@pytest.mark.parametrize("bad_title", ["Electronics Import Guide", "Kenya electronics duty"])
def test_invalid_title_is_rejected_before_any_model_call(run, capsys, bad_title):
    assert main_mod.main([*_ARGS, "--title", bad_title]) == 1
    out = capsys.readouterr().out
    assert "invalid --title" in out
    assert run["llm_calls"] == 0 and run["posts"] == []


def test_more_titles_than_keywords_is_rejected_before_any_model_call(run, capsys):
    args = [
        "--keyword", "Kenya electronics duty", "--country", "KE",
        "--title", _FORCED_TITLE,
        "--title", "Kenya Electronics Duty: Another Headline",
    ]
    assert main_mod.main(args) == 1
    assert "at most one title per keyword" in capsys.readouterr().out
    assert run["llm_calls"] == 0 and run["posts"] == []


def test_fewer_titles_leave_remaining_keywords_to_the_model(run):
    args = [
        "--keyword", "Kenya electronics duty",
        "--keyword", "Kenya electronics",
        "--country", "KE", "--category", "electronics",
        "--title", _FORCED_TITLE,
    ]
    assert main_mod.main(args) == 0
    assert len(run["posts"]) == 2
    assert run["posts"][0]["json"]["title"] == _FORCED_TITLE
    assert run["posts"][1]["json"]["title"] == _DRAFT["title"]


# ── Optional immediate publication ──────────────────────────────────────────


def test_publish_flag_sends_is_published_on_the_live_post(run, capsys):
    assert main_mod.main([*_ARGS, "--publish"]) == 0
    assert run["posts"][0]["json"]["is_published"] is True
    out = capsys.readouterr().out
    assert "generating (published)" in out


def test_publish_dry_run_sends_nothing_but_previews_published_status(run, capsys):
    assert main_mod.main([*_ARGS, "--publish", "--dry-run"]) == 0
    assert run["posts"] == []
    out = capsys.readouterr().out
    assert "generating (published)" in out
    assert "status:   published" in out
