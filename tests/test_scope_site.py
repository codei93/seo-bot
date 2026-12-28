"""Tests for sites that declare their own scope axes (the generic profile)."""

import json

import pytest

import main as main_mod
from app import publish as publish_mod
from app import store
from app.clients import llm
from app.facts import parse_data
from app.generation import keywords, links, prompts, research, writer
from app.models import ArticleContext, Draft
from app.publish import publish_scope_draft
from app.sites import AxisSpec, PageLink, Site, Vocab
from helpers import fixture_ref_locations, make_site


def _scope_site(**overrides) -> Site:
    fields = dict(
        id="visaviewing",
        name="VisaViewing",
        author="viewviewing",
        base_url="https://visaview.com",
        intro="You are the content writer for VisaViewing, a visa requirements site.",
        topic_scope="You write ONLY about visa requirements, fees and application steps.",
        cta="the VisaViewing checker",
        image_fallbacks=("passport stamps", "airport departure board"),
        home_anchor="VisaViewing checker",
        blog_path="/en/blog",
        blog_anchor="visa guides",
        post_path="/en/blog/{slug}",
        pages={
            "destination": PageLink(
                path="/en/{origin_key}/{key}",
                anchor="{origin_name} to {name} visa requirements",
            ),
        },
        api_url="https://visaview.com/api/blog-posts",
        api_token="visa-token",
        about_file_path="",
        reference_paths=fixture_ref_locations(),
        axes=(
            AxisSpec(key="origin", label="Origin country", flag="origin"),
            AxisSpec(key="destination", label="Destination country", flag="destination"),
            AxisSpec(key="visa_type", label="Visa type", flag="visa-type"),
        ),
        vocab=Vocab(
            rate_noun="visa rules and fees",
            charge_names=("visa fee", "processing time", "required documents"),
            formula_name="application cost formula",
            figure_noun="figures",
            target_noun="route",
            niche_rule=(
                "Every article must be about one origin country, one destination "
                "country, and one visa type from the allowed lists."
            ),
            example_subject="the total cost and timeline for a sample traveller",
            faq_answer_template=(
                "Yes. For travellers in this situation, budget for {charges}. "
                "Use {cta} to check the exact requirements for the trip."
            ),
            cluster_templates=(
                "{origin} to {destination} visa requirements",
                "{destination} visa for {origin} citizens",
                "{visa_type} visa {destination} from {origin}",
            ),
            fallback_h2_topics=(
                "Do {origin} citizens need a visa for {destination}?",
                "Which {destination} visa type applies: {visa_type}?",
                "Required documents for the {visa_type} visa",
                "Fees and total cost for {origin} applicants",
            ),
            research_subject_template=(
                "This is about {origin} passport holders applying for a {visa_type} "
                "visa to enter {destination} ({charge_list}, {rate_noun})."
            ),
        ),
    )
    fields.update(overrides)
    return Site(**fields)


def _scope_raw() -> dict:
    return {
        "schema": 1,
        "site": "visaviewing",
        "generated_at": "2099-01-01T00:00:00+00:00",
        "axes": {
            "origin": [
                {"key": "nigeria", "name": "Nigeria", "attrs": {"code": "NG", "slug": "nigeria"}}
            ],
            "destination": [
                {"key": "usa", "name": "United States",
                 "attrs": {"code": "US", "slug": "usa"}}
            ],
            "visa_type": [
                {"key": "usa-b1b2", "name": "B1/B2 Business & Tourism",
                 "attrs": {"code": "B1B2", "destination": "usa"}}
            ],
        },
        "facts": [
            {"scope": {}, "label": "About VisaViewing",
             "text": "VisaViewing covers 1 origin and 1 destination.", "source": "db"},
            {"scope": {"origin": "nigeria", "destination": "usa"}, "label": "Nigeria → United States",
             "text": "Visa status: visa-required.", "source": "VisaViewing database (visa_requirements)",
             "updated": "2026-12-01"},
            {"scope": {"destination": "usa", "visa_type": "usa-b1b2"},
             "label": "United States — B1/B2 Business & Tourism",
             "text": "Fee: $185. Processing: 5-30 days.", "source": "VisaViewing database (visa_types)",
             "updated": "2026-12-01"},
        ],
        "posts": [
            {"slug": "nigeria-usa-b1b2-visa", "title": "Nigeria to USA B1/B2 Visa",
             "url": "https://visaview.com/en/blog/nigeria-usa-b1b2-visa",
             "scope": {"origin": "nigeria", "destination": "usa", "visa_type": "usa-b1b2"},
             "published_at": "2026-11-20T00:00:00+00:00"},
            {"slug": "nigeria-usa-general", "title": "Nigeria to USA Visa Overview",
             "url": "https://visaview.com/en/blog/nigeria-usa-general",
             "scope": {"origin": "nigeria", "destination": "usa"},
             "published_at": "2026-11-10T00:00:00+00:00"},
        ],
    }


def _scope_data():
    return parse_data(_scope_raw(), "visaviewing")


def _scope_entities(data, *pairs):
    return tuple((axis, data.find(axis, identifier)) for axis, identifier in pairs)


def _scope_ctx():
    site = _scope_site()
    data = _scope_data()
    scope = _scope_entities(data, ("origin", "NG"), ("destination", "US"), ("visa_type", "usa-b1b2"))
    return site, data, scope, keywords.build_scope_context(site, data, scope)


def _draft(**overrides) -> Draft:
    fields = dict(
        title="Nigeria to USA B1/B2 Visa Requirements Explained",
        meta_description=(
            "Nigeria to USA B1/B2 visa requirements explained: fees, documents and "
            "processing times for Nigerian applicants in 2026."
        ),
        content="## Nigeria to USA B1/B2 visa requirements\n\nApply with the fee.",
        category="",
        image_query="passport airport",
        tldr="Nigeria to USA B1/B2 visa requirements depend on the fee and documents.",
        keyword_cluster=("a", "b", "c", "d"),
        faqs=tuple({"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)),
    )
    fields.update(overrides)
    return Draft(**fields)


# ── Site/axis parsing + storage ──────────────────────────────────────────────


def test_axes_parse_from_site_config_and_store_roundtrip(tmp_path):
    config = {
        "id": "visaviewing",
        "name": "VisaViewing",
        "base_url": "https://visaview.com",
        "intro": "Intro",
        "topic_scope": "Scope",
        "axes": {
            "origin": {"label": "Origin country", "flag": "origin"},
            "destination": {"label": "Destination country"},
        },
        "links": {},
        "vocab": {
            "rate_noun": "visa fees",
            "charge_names": ["visa fee"],
            "cluster_templates": ["{origin} to {destination} visa"],
            "fallback_h2_topics": ["Do {origin} citizens need a visa?"],
            "faq_answer_template": "Budget for {charges} via {cta}.",
        },
    }
    path = tmp_path / "site.json"
    path.write_text(json.dumps(config))
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    from app.seed_site import seed
    seed(engine, path)
    site = __import__("app.sites", fromlist=["load_site"]).load_site(engine, "visaviewing")
    assert [(a.key, a.label, a.flag) for a in site.axes] == [
        ("origin", "Origin country", "origin"),
        ("destination", "Destination country", "destination"),
    ]
    assert site.vocab.charge_names == ("visa fee",)
    assert site.vocab.cluster_templates == ("{origin} to {destination} visa",)
    assert site.vocab.faq_answer_template == "Budget for {charges} via {cta}."


def test_site_without_axes_keeps_legacy_profile():
    assert make_site().axes == ()


def test_ensure_schema_adds_axes_column_to_an_older_sites_table(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'old.db'}"
    engine = store.make_engine(db_url)
    with engine.begin() as conn:
        conn.execute(store.sa.text(
            "CREATE TABLE sites (slug VARCHAR(100) PRIMARY KEY, name VARCHAR(255) NOT NULL, "
            "author VARCHAR(255) NOT NULL, base_url VARCHAR(500) NOT NULL, intro TEXT NOT NULL, "
            "topic_scope TEXT NOT NULL, cta VARCHAR(255), image_fallbacks JSON, links JSON, "
            "vocab JSON, api_url VARCHAR(500), api_token VARCHAR(500) NOT NULL DEFAULT '', "
            "about_file_path VARCHAR(1000))"
        ))
    store.ensure_schema(engine)
    columns = {c["name"] for c in store.sa.inspect(engine).get_columns("sites")}
    assert "axes" in columns


# ── Context, cluster, research, links ────────────────────────────────────────


def test_scope_context_gathers_matching_facts_and_all_options():
    site, data, scope, ctx = _scope_ctx()
    assert ctx.entity_scope == scope
    assert len(ctx.fact_lines) == 3
    assert any("Fee: $185" in line for line in ctx.fact_lines)
    assert any("Visa status: visa-required" in line for line in ctx.fact_lines)
    assert dict(ctx.scope_options) == {
        "origin": ("Nigeria",),
        "destination": ("United States",),
        "visa_type": ("B1/B2 Business & Tourism",),
    }
    assert keywords.subject(ctx) == "Nigeria · United States · B1/B2 Business & Tourism"
    assert keywords.pick_category(ctx) is None


def test_scope_cluster_uses_site_templates():
    site, _, scope, _ = _scope_ctx()
    cluster = research.build_cluster(
        "Nigeria to USA B1/B2 visa requirements", None, None, site=site, entity_scope=scope
    )
    assert cluster[0] == "Nigeria to USA B1/B2 visa requirements"
    assert "Nigeria to United States visa requirements" in cluster
    assert "United States visa for Nigeria citizens" in cluster
    assert "B1/B2 Business & Tourism visa United States from Nigeria" in cluster
    assert 4 <= len(cluster) <= 6


def test_scope_research_fallback_and_prompt_use_scope_wording(monkeypatch):
    site, _, scope, _ = _scope_ctx()
    seen = {}

    def _fail(cfg, messages, **kw):
        seen["prompt"] = messages[0]["content"]
        raise llm.LLMError("offline")

    monkeypatch.setattr(research.llm, "chat", _fail)
    result, used_fallback = research.research_scope_serp(None, "Nigeria to USA B1/B2 visa requirements", scope, site)
    assert used_fallback is True
    assert result.h2_topics[0] == "Do Nigeria citizens need a visa for United States?"
    assert any("Fees and total cost for Nigeria applicants" in t for t in result.h2_topics)
    prompt = seen["prompt"]
    assert "Nigeria passport holders applying for a B1/B2 Business & Tourism visa to enter United States" in prompt
    assert "visa fee, processing time or required documents" in prompt
    assert "importing" not in prompt


def test_scope_links_build_route_page_related_posts_and_sources():
    site, data, scope, _ = _scope_ctx()
    ctx = links.build_scope_links(site, data, scope, current_slug="nigeria-usa-general")
    urls = [l.url for l in ctx.internal]
    assert urls[0] == "https://visaview.com"
    assert "https://visaview.com/en/blog" in urls
    assert "https://visaview.com/en/nigeria/usa" in urls
    assert "https://visaview.com/en/blog/nigeria-usa-b1b2-visa" in urls
    assert "https://visaview.com/en/blog/nigeria-usa-general" not in urls
    assert len(ctx.external) >= 2
    assert all(l.external for l in ctx.external)


# ── Prompts and writer ───────────────────────────────────────────────────────


def test_scope_prompts_use_axes_facts_and_vocab_without_import_niche():
    site, _, _, ctx = _scope_ctx()
    from app.generation.references import refs_for

    refs = refs_for(site)
    system = prompts.scope_system_prompt(
        ctx, keyword="Nigeria to USA B1/B2 visa requirements", refs=refs, site=site
    )
    assert "Allowed values for Origin country" in system
    assert "Every article must be about one origin country, one destination country" in system
    assert "Quote those exact figures" in system
    assert "importing" not in system
    assert "percentage" not in system.lower()
    assert '"category": "" (empty string' in system

    user = prompts.scope_user_prompt(
        ctx,
        keyword="Nigeria to USA B1/B2 visa requirements",
        research=research.ResearchResult(
            format="guide", word_count_target=1200, h2_topics=("A", "B", "C"),
            paa_questions=(), competitor_gap="", pages_read=0,
        ),
        cluster=["Nigeria to USA B1/B2 visa requirements"],
        links=links.build_scope_links(site, _scope_data(), ctx.entity_scope),
        refs=refs,
        site=site,
    )
    assert "Origin country: Nigeria" in user
    assert "Destination country: United States" in user
    assert "Visa type: B1/B2 Business & Tourism" in user
    assert "REAL visa rules and fees from the VisaViewing database" in user
    assert "Fee: $185" in user
    assert "the total cost and timeline for a sample traveller" in user
    assert "landed cost" not in user.lower()
    assert "Product category" not in user


def test_generic_draft_prompt_and_backfill_faq_wording(monkeypatch):
    site, data, scope, ctx = _scope_ctx()
    draft_obj = {
        "title": "Nigeria to USA B1/B2 Visa Requirements Explained",
        "meta_description": (
            "Nigeria to USA B1/B2 visa requirements explained: fees, documents and "
            "processing times for Nigerian applicants in 2026."
        ),
        "content": (
            "## Nigeria to USA B1/B2 visa requirements\n\n"
            "Apply with the fee. No extra phrase here."
        ),
        "category": "",
        "image_query": "passport airport",
        "tldr": "Nigeria to USA B1/B2 visa requirements depend on the fee and documents.",
        "keyword_cluster": ["a", "b", "c", "d"],
        "faqs": [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)],
    }
    calls = []

    def _chat(cfg, messages, **kw):
        calls.append(messages[0]["content"])
        return json.dumps(draft_obj)

    monkeypatch.setattr(writer.llm, "chat", _chat)
    serp = research.ResearchResult(
        format="guide", word_count_target=50, h2_topics=("A", "B", "C"),
        paa_questions=(), competitor_gap="", pages_read=0,
    )
    link_ctx = links.build_scope_links(site, data, scope)
    draft, _issues = writer.generate_draft(
        None, ctx, [], site=site, category=None,
        keyword="Nigeria to USA B1/B2 visa requirements",
        research=serp, cluster=["Nigeria to USA B1/B2 visa requirements"],
        links=link_ctx, refs=__import__("app.generation.references", fromlist=["refs_for"]).refs_for(site),
        required_keywords=("Nigeria visa fee guide",),
    )
    assert draft.category == ""
    assert any("nigeria visa fee guide" in f["question"].lower() for f in draft.faqs)
    # The template appends the phrase as a question and answers in visa wording.
    backfilled = [f for f in draft.faqs if "nigeria visa fee guide" in f["question"].lower()][0]
    assert "budget for visa fee, processing time and required documents" in backfilled["answer"]
    assert "the VisaViewing checker" in backfilled["answer"]
    assert "Commercial imports" not in backfilled["answer"]
    assert "visa rules and fees" in calls[0]


# ── Publish ──────────────────────────────────────────────────────────────────


def test_publish_scope_draft_rejects_empty_scope_and_sends_scope_on_dry_run():
    site = _scope_site()
    draft = _draft()
    rejected = publish_scope_draft(site, draft, {}, "https://img.test/c.jpg", keyword="kw")
    assert rejected.status == "rejected"

    result = publish_scope_draft(
        site, draft,
        {"origin": "nigeria", "destination": "usa", "visa_type": "usa-b1b2", "extra": ""},
        "https://img.test/c.jpg",
        keyword="Nigeria to USA B1/B2 visa requirements",
        dry_run=True,
    )
    assert result.status == "created"
    assert "dry-run" in result.detail


def test_publish_scope_draft_posts_generic_payload(monkeypatch):
    site = _scope_site()
    sent = {}

    class _Resp:
        status_code = 201
        text = ""

        def json(self):
            return {"url": "https://visaview.com/en/blog/nigeria-to-usa-b1b2-visa-requirements-explained"}

    def _post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, json=json, headers=headers)
        return _Resp()

    monkeypatch.setattr(publish_mod.requests, "post", _post)
    result = publish_scope_draft(
        site, _draft(),
        {"origin": "nigeria", "destination": "usa", "visa_type": "usa-b1b2"},
        "https://img.test/c.jpg",
        keyword="Nigeria to USA B1/B2 visa requirements",
        secondary_keywords=("Nigeria visa fee",),
    )
    assert result.status == "created"
    assert result.url.startswith("https://visaview.com/en/blog/")
    assert sent["url"] == "https://visaview.com/api/blog-posts"
    assert sent["headers"]["Authorization"] == "Bearer visa-token"
    body = sent["json"]
    assert body["scope"] == {"origin": "nigeria", "destination": "usa", "visa_type": "usa-b1b2"}
    assert "category" not in body
    assert body["secondary_keywords"] == ["Nigeria visa fee"]


# ── End-to-end main flow ─────────────────────────────────────────────────────


@pytest.fixture
def scope_run(tmp_path, monkeypatch):
    db_url = f"sqlite:///{tmp_path / 'bot.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    engine = store.make_engine(db_url)
    store.ensure_schema(engine)

    data_path = tmp_path / "visaviewing-data.json"
    data_path.write_text(json.dumps(_scope_raw()))

    site = _scope_site(about_file_path=str(data_path))
    store.upsert_site(
        engine, site.id,
        name=site.name, author=site.author, base_url=site.base_url,
        intro=site.intro, topic_scope=site.topic_scope, cta=site.cta,
        image_fallbacks=list(site.image_fallbacks),
        links={
            "home_anchor": site.home_anchor,
            "blog": {"path": site.blog_path, "anchor": site.blog_anchor},
            "post_path": site.post_path,
            "pages": {
                axis: {"path": p.path, "anchor": p.anchor} for axis, p in site.pages.items()
            },
        },
        vocab={
            "rate_noun": site.vocab.rate_noun,
            "charge_names": list(site.vocab.charge_names),
            "formula_name": site.vocab.formula_name,
            "figure_noun": site.vocab.figure_noun,
            "target_noun": site.vocab.target_noun,
            "niche_rule": site.vocab.niche_rule,
            "example_subject": site.vocab.example_subject,
            "faq_answer_template": site.vocab.faq_answer_template,
            "cluster_templates": list(site.vocab.cluster_templates),
            "fallback_h2_topics": list(site.vocab.fallback_h2_topics),
            "research_subject_template": site.vocab.research_subject_template,
        },
        axes={
            spec.key: {"label": spec.label, "flag": spec.flag} for spec in site.axes
        },
        api_url=site.api_url,
        api_token=site.api_token,
        about_file_path=str(data_path),
    )
    for kind, path in fixture_ref_locations().items():
        store.set_reference(engine, site.id, kind, path)
    monkeypatch.delenv("VISAVIEWING_API_URL", raising=False)

    rec = {"prompts": [], "posts": [], "llm_calls": 0, "engine": engine}
    draft_obj = {
        "title": "Nigeria to USA B1/B2 Visa Requirements Explained",
        "meta_description": (
            "Nigeria to USA B1/B2 visa requirements explained: fees, documents and "
            "processing times for Nigerian applicants in 2026."
        ),
        "content": (
            "## Nigeria to USA B1/B2 visa requirements\n\n"
            "Nigerian applicants pay the visa fee. Apply early."
        ),
        "category": "",
        "image_query": "passport airport",
        "tldr": "Nigeria to USA B1/B2 visa requirements cover the visa fee and documents.",
        "keyword_cluster": ["a", "b", "c", "d"],
        "faqs": [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)],
    }

    def _chat(cfg, messages, **kw):
        rec["llm_calls"] += 1
        if kw.get("stage") == "research":
            raise llm.LLMError("no search in tests")
        rec["prompts"].append(messages[0]["content"])
        return json.dumps(draft_obj)

    class _Resp:
        status_code = 201
        text = ""

        def json(self):
            return {
                "url": "https://visaview.com/en/blog/nigeria-to-usa-b1b2-visa-requirements-explained"
            }

    def _post(url, json=None, headers=None, timeout=None):
        rec["posts"].append({"url": url, "json": json, "headers": headers})
        return _Resp()

    monkeypatch.setattr(llm, "chat", _chat)
    monkeypatch.setattr(main_mod.unsplash, "fetch_cover", lambda cfg, *q: "https://img.test/visa.jpg")
    monkeypatch.setattr(publish_mod.requests, "post", _post)
    return rec


_SCOPE_ARGS = [
    "--keyword", "Nigeria to USA B1/B2 visa requirements",
    "--origin", "NG", "--destination", "US", "--visa-type", "usa-b1b2",
]


def test_scope_site_end_to_end_publishes_with_axis_flags(scope_run, capsys):
    assert main_mod.main(_SCOPE_ARGS) == 0
    assert len(scope_run["posts"]) == 1
    sent = scope_run["posts"][0]
    assert sent["url"] == "https://visaview.com/api/blog-posts"
    assert sent["headers"]["Authorization"] == "Bearer visa-token"
    body = sent["json"]
    assert body["scope"] == {"origin": "nigeria", "destination": "usa", "visa_type": "usa-b1b2"}
    assert body["author"] == "viewviewing"
    assert body["cover_image_url"] == "https://img.test/visa.jpg"
    assert "is_published" not in body
    assert "category" not in body

    prompt = scope_run["prompts"][0]
    assert "VisaViewing" in prompt
    assert "Origin country: Nigeria" in prompt
    assert "REAL visa rules and fees from the VisaViewing database" in prompt
    assert "Fee: $185" in prompt
    assert "https://visaview.com/en/nigeria/usa" in prompt
    assert "importing" not in prompt
    assert "DutyPricing" not in prompt

    out = capsys.readouterr().out
    assert "https://visaview.com/en/blog/nigeria-to-usa-b1b2-visa-requirements-explained" in out


def test_scope_site_dry_run_needs_no_token_and_records_nothing(scope_run, capsys):
    store.upsert_site(scope_run["engine"], "visaviewing", api_token="")
    assert main_mod.main([*_SCOPE_ARGS, "--dry-run"]) == 0
    assert scope_run["posts"] == []
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "Nigeria · United States · B1/B2 Business & Tourism" in out


def test_scope_site_reports_missing_scope_and_unknown_axis_value(scope_run, capsys):
    assert main_mod.main(["--keyword", "Nigeria to USA B1/B2 visa requirements"]) == 1
    out = capsys.readouterr().out
    assert "has no scope value" in out

    unknown = [
        "--keyword", "Nigeria to USA B1/B2 visa requirements",
        "--origin", "NG", "--destination", "Atlantis",
    ]
    assert main_mod.main(unknown) == 1
    out = capsys.readouterr().out
    assert "unknown destination country: 'Atlantis'" in out


def test_scope_site_requires_api_token_before_model_calls(scope_run, capsys):
    store.upsert_site(scope_run["engine"], "visaviewing", api_token="")
    assert main_mod.main(_SCOPE_ARGS) == 1
    assert scope_run["llm_calls"] == 0
    assert "not configured" in capsys.readouterr().out
