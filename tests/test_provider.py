"""Offline tests for the provider axis and the nullable country/category axes.

`blog_posts.provider_id` / `country_id` / `category_id` are all nullable, so a
post may be scoped by any combination of the three. These tests pin the two
behaviours that are easy to regress:

1. A provider-only post (no country, no category) flows through the whole
   pipeline — context, cluster, links, prompts, draft parsing, row build —
   without a crash and without a blank field leaking into a prompt.
2. It never quotes a tax percentage. A rate is only authoritative for one
   jurisdiction, so a cross-country post that stated one would be wrong
   everywhere else; the prompt must forbid it and supply no figures.

No network: `openclaw.chat` is monkeypatched where a model call is needed.
"""

import json
from pathlib import Path

import pytest

from app.generation import keywords as kw
from app.generation import links as links_mod
from app.generation import prompts, research, writer
from app.generation.references import Refs, default_refs
from app.models import (
    ArticleContext,
    Category,
    Country,
    Draft,
    KeywordTarget,
    LinkContext,
    Provider,
    ResearchResult,
)
from app.publish import build_row, publish_draft

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "references"
_KE = Country(id="ke", name="Kenya", code="KE", currency_code="KES", de_minimis_usd=100)
_ALI = Provider(id="ali", name="AliExpress", base_url="https://aliexpress.com")
_CATS = [
    Category(id="cat-elec", name="Electronics", slug="electronics"),
    Category(id="cat-cloth", name="Clothing", slug="clothing"),
]
_RESEARCH = ResearchResult(
    format="guide", word_count_target=1200, h2_topics=("A", "B", "C"), paa_questions=("Q1?",)
)


# ── KeywordTarget validity ───────────────────────────────────────────────────


def test_target_with_provider_only_is_valid():
    """A marketplace post needs no country: the provider is its subject."""
    t = KeywordTarget(keyword="Does AliExpress charge import duty", provider=_ALI)
    assert t.is_valid
    assert t.is_provider_only


def test_target_with_no_axis_is_invalid():
    """No country, category, or provider means nothing to write about."""
    assert not KeywordTarget(keyword="import duty").is_valid


def test_target_with_provider_and_country_is_not_provider_only():
    """Both axes set → the post is country-scoped and gets real rates."""
    t = KeywordTarget(keyword="AliExpress duty in Kenya", country=_KE, provider=_ALI)
    assert t.is_valid
    assert not t.is_provider_only


# ── Context building ─────────────────────────────────────────────────────────


def test_context_without_country_has_no_rate_lines():
    """No country → no authoritative percentages, but every category offered."""
    ctx = kw.build_context(None, _CATS, [], provider=_ALI)
    assert ctx.rate_lines == []
    assert ctx.category_names == ["Electronics", "Clothing"]
    assert ctx.provider is _ALI


def test_pick_category_returns_none_without_country():
    """A provider-only post stays category-free rather than guessing one."""
    ctx = kw.build_context(None, _CATS, [], provider=_ALI)
    assert kw.pick_category(ctx) is None


def test_pick_category_still_validates_explicit_choice():
    """An explicit --category is honoured even with no country."""
    ctx = kw.build_context(None, _CATS, [], provider=_ALI)
    assert kw.pick_category(ctx, "electronics") == "Electronics"
    with pytest.raises(ValueError):
        kw.pick_category(ctx, "Nonexistent")


def test_subject_falls_back_to_provider():
    """Error/trace labels name the provider when there is no country."""
    assert kw.subject(kw.build_context(None, _CATS, [], provider=_ALI)) == "AliExpress"
    assert kw.subject(kw.build_context(_KE, _CATS, [])) == "Kenya"


def test_filter_rate_lines_empty_without_category():
    """An all-category post has no single rate line to quote."""
    ctx = kw.build_context(_KE, _CATS, [])
    assert kw.filter_rate_lines(ctx, None) == []


# ── Cluster ──────────────────────────────────────────────────────────────────


def test_cluster_for_provider_only_uses_marketplace_intent():
    """Phrases name the provider, and none contains a dangling axis."""
    cluster = research.build_cluster("Does AliExpress charge import duty", None, None, provider=_ALI)
    assert 4 <= len(cluster) <= 6
    assert cluster[0] == "Does AliExpress charge import duty"
    assert all("AliExpress" in c for c in cluster[1:])
    # No template left a hole where the country/category would have gone.
    joined = " ".join(cluster)
    assert "  " not in joined
    assert " in ." not in joined


def test_cluster_combines_provider_and_country():
    cluster = research.build_cluster("AliExpress duty Kenya", _KE, "Electronics", provider=_ALI)
    joined = " ".join(cluster).lower()
    assert "aliexpress" in joined
    assert "kenya" in joined
    assert "electronics" in joined


def test_cluster_country_only_has_no_empty_category_gap():
    """A country post with no category must not emit ' import duty Kenya'."""
    cluster = research.build_cluster("Kenya import duty", _KE, None)
    assert all("  " not in c for c in cluster)
    assert all(c.strip() == c for c in cluster)


# ── Research fallback ────────────────────────────────────────────────────────


def test_research_fallback_h2s_have_no_blank_axis():
    """Provider-only fallback headings name the provider, never an empty slot."""
    h2 = research._fallback("kw", "", "", "AliExpress").h2_topics
    assert any("AliExpress" in t for t in h2)
    assert all("  " not in t for t in h2)
    # No heading references a country when none was given.
    assert not any(t.endswith(" in ?") or t.endswith(" in ") for t in h2)


def test_research_subject_line_omits_missing_axes():
    """The research prompt's subject sentence never has a double space."""
    line = research._subject_line("", "", "AliExpress")
    assert "AliExpress" in line
    assert "  " not in line


# ── Links ────────────────────────────────────────────────────────────────────


def test_internal_links_skip_country_page_when_no_country():
    """There is no provider page on the site, so only home + blog are static."""
    out = links_mod.build_internal_links(None, None, provider=_ALI)
    urls = [l.url for l in out]
    assert "https://dutypricing.com/en" in urls
    assert "https://dutypricing.com/en/blog" in urls
    # No country segment was invented.
    assert not any(u.rstrip("/").endswith("/en/ali") for u in urls)


def test_external_links_fall_back_to_global_without_country():
    """A cross-country post cites the global authorities, not one revenue body."""
    refs = Refs(_FIXTURES)
    ctx = links_mod.build_links(None, None, None, refs=refs, provider=_ALI)
    assert len(ctx.external) >= 1
    # The Kenya-specific source must not be picked for a country-less post.
    assert not any("kra.go.ke" in l.url for l in ctx.external)


# ── Prompts ──────────────────────────────────────────────────────────────────


def _system(**kwargs):
    return prompts.system_prompt(
        ["Kenya", "Nigeria"], ["Electronics"], keyword="kw", refs=default_refs(), **kwargs
    )


def test_system_prompt_provider_only_drops_one_country_rule():
    """The old 'ONE of the allowed countries' rule would contradict the task."""
    sp = _system(provider="AliExpress", country_scoped=False, category_scoped=False)
    assert "Every article must be about importing a specific category into ONE" not in sp
    assert "AliExpress" in sp
    assert "Do NOT single out one country" in sp


def test_system_prompt_forbids_percentages_without_country():
    """The guardrail that stops a cross-country post inventing 'typical' rates."""
    sp = _system(provider="AliExpress", country_scoped=False, category_scoped=False)
    assert "must NOT state any" in sp
    assert "landed-cost FORMULA" in sp
    # And the contract asks for an empty category rather than a guess.
    assert '"category": "" (empty string' in sp


def test_system_prompt_country_scoped_keeps_original_rules():
    """The classic path is unchanged — no regression for existing keywords."""
    sp = _system()
    assert "Every article must be about importing a specific category into ONE" in sp
    assert "Quote those exact percentages" in sp
    assert '"category": "exactly one of the allowed categories"' in sp


def test_user_prompt_omits_empty_target_fields():
    """A blank 'Target country:' reads as a field to fill in — a weak model will."""
    up = prompts.user_prompt(
        "", "", 0.0, [],
        category="", keyword="Does AliExpress charge import duty",
        research=_RESEARCH, cluster=["a"], links=LinkContext(), refs=default_refs(),
        provider="AliExpress", provider_url="https://aliexpress.com",
        all_countries=("Kenya", "Nigeria"),
    )
    assert "Marketplace: AliExpress" in up
    assert "Local currency:" not in up      # no currency without a country
    assert "De-minimis threshold:" not in up
    assert "Target country: none" in up
    assert "Kenya, Nigeria" in up           # the markets it addresses
    assert "Do NOT state any duty" in up


def test_user_prompt_country_scoped_still_injects_rates():
    up = prompts.user_prompt(
        "Kenya", "KES", 100.0, ["- Electronics: 0% import duty, 16% VAT, 0% excise, 4.5% levy"],
        category="Electronics", keyword="kw", research=_RESEARCH,
        cluster=["a"], links=LinkContext(), refs=default_refs(),
    )
    assert "Target country: Kenya" in up
    assert "Local currency: KES" in up
    assert "quote these exactly" in up
    assert "16% VAT" in up


# ── Draft parsing ────────────────────────────────────────────────────────────

_DRAFT_OBJ = {
    "title": "Does AliExpress Charge Import Duty",
    "meta_description": "A guide to AliExpress duties.",
    "content": "Does AliExpress charge import duty? Here is the answer.",
    "category": "",
    "image_query": "customs inspection cargo",
    "tldr": "Does AliExpress charge import duty — not at checkout, but customs will.",
    "faqs": [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)],
}


def test_to_draft_accepts_empty_category_when_not_required():
    """An empty category is the contract being met on an all-category post."""
    draft = writer._to_draft(dict(_DRAFT_OBJ), category_required=False)
    assert draft.category == ""
    assert draft.title == _DRAFT_OBJ["title"]


def test_to_draft_rejects_empty_category_when_required():
    """The original guard still fires on a category-scoped post."""
    with pytest.raises(ValueError, match="category"):
        writer._to_draft(dict(_DRAFT_OBJ), category_required=True)


def test_generate_draft_provider_only(monkeypatch):
    """End-to-end (mocked model): a provider-only context yields a valid Draft."""
    monkeypatch.setattr(
        writer.openclaw, "chat", lambda cfg, messages: f"```json\n{json.dumps(_DRAFT_OBJ)}\n```"
    )
    ctx = ArticleContext(country=None, rate_lines=[], category_names=["Electronics"], provider=_ALI)
    draft = writer.generate_draft(
        None, ctx, ["Electronics"],
        category=None, keyword="Does AliExpress charge import duty",
        research=_RESEARCH, cluster=["a", "b"], links=LinkContext(), refs=default_refs(),
        all_countries=("Kenya", "Nigeria"),
    )
    assert draft.category == ""
    assert draft.title == _DRAFT_OBJ["title"]


def test_generate_draft_provider_only_prompt_has_no_rates(monkeypatch):
    """The assembled prompt must carry no percentages for a cross-country post."""
    seen: dict = {}

    def _capture(cfg, messages):
        seen["prompt"] = messages[0]["content"]
        return f"```json\n{json.dumps(_DRAFT_OBJ)}\n```"

    monkeypatch.setattr(writer.openclaw, "chat", _capture)
    ctx = ArticleContext(country=None, rate_lines=[], category_names=["Electronics"], provider=_ALI)
    writer.generate_draft(
        None, ctx, ["Electronics"],
        category=None, keyword="kw", research=_RESEARCH, cluster=["a"],
        links=LinkContext(), refs=default_refs(), all_countries=("Kenya",),
    )
    prompt = seen["prompt"]
    assert "TAX RATES: none supplied" in prompt
    # No rate line leaked in, and the model is told not to state one.
    assert "% import duty" not in prompt
    assert "Do NOT state any duty" in prompt


# ── Row building / publish ───────────────────────────────────────────────────


def _draft(category=""):
    return Draft(
        title="Does AliExpress Charge Import Duty",
        meta_description="m",
        content="Body.",
        category=category,
        image_query="q",
        faqs=({"question": "Q?", "answer": "A."},),
    )


def test_build_row_provider_only_nulls_country_and_category():
    row = build_row(_draft(), None, None, None, "DutyBridge", provider=_ALI)
    assert row["provider_id"] == "ali"
    assert row["country_id"] is None
    assert row["category_id"] is None


def test_build_row_all_three_axes():
    row = build_row(_draft("Electronics"), _KE, _CATS[0], None, "DutyBridge", provider=_ALI)
    assert (row["provider_id"], row["country_id"], row["category_id"]) == (
        "ali", "ke", "cat-elec",
    )


def test_build_row_country_only_nulls_provider():
    """Existing country posts keep working and write a null provider_id."""
    row = build_row(_draft("Electronics"), _KE, _CATS[0], None, "DutyBridge")
    assert row["provider_id"] is None
    assert row["country_id"] == "ke"


class _FakeDB:
    """Stand-in for the supabase client: no existing slugs, records inserts."""

    def __init__(self):
        self.inserted: list[dict] = []

    def table(self, name):
        return self

    def select(self, *a, **k):
        return self

    def eq(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def insert(self, row):
        self.inserted.append(row)
        return self

    def execute(self):
        # Empty on the `slug_exists` SELECT (nothing inserted yet), then the new
        # row on the INSERT — which is what `insert_draft` requires to be non-empty.
        class _Result:
            data = self.inserted[-1:] if self.inserted else []

        return _Result()


def test_publish_draft_provider_only_is_not_rejected():
    """The category post-filter must not bin a legitimately category-free post."""
    db = _FakeDB()
    result = publish_draft(
        db, _draft(), None, _CATS, None, "DutyBridge",
        provider=_ALI, category_expected=False,
    )
    assert result.status == "created"
    assert db.inserted[0]["provider_id"] == "ali"
    assert db.inserted[0]["category_id"] is None


def test_publish_draft_rejects_when_every_axis_is_null():
    """A post filed under nothing would be unreachable by any site filter."""
    result = publish_draft(
        _FakeDB(), _draft(), None, _CATS, None, "DutyBridge",
        category_expected=False,
    )
    assert result.status == "rejected"
    assert "no country, category, or provider" in result.detail


def test_publish_draft_still_rejects_invented_category_when_expected():
    """The original off-niche guard is unchanged on a category-scoped post."""
    result = publish_draft(
        _FakeDB(), _draft("Spaceships"), _KE, _CATS, None, "DutyBridge",
    )
    assert result.status == "rejected"
    assert "not a known category" in result.detail


def test_publish_draft_keeps_volunteered_category_on_unscoped_post():
    """If the model names a real category anyway, we file under it."""
    db = _FakeDB()
    result = publish_draft(
        db, _draft("Electronics"), None, _CATS, None, "DutyBridge",
        provider=_ALI, category_expected=False,
    )
    assert result.status == "created"
    assert db.inserted[0]["category_id"] == "cat-elec"


def test_publish_draft_drops_invented_category_on_unscoped_post():
    """An invented category is dropped, not fatal — it was never the point."""
    db = _FakeDB()
    result = publish_draft(
        db, _draft("Spaceships"), None, _CATS, None, "DutyBridge",
        provider=_ALI, category_expected=False,
    )
    assert result.status == "created"
    assert db.inserted[0]["category_id"] is None


# ── Backfill wording ─────────────────────────────────────────────────────────


def test_backfill_faqs_without_country_avoids_naming_one():
    """A provider-only post must not claim a country it never scoped to."""
    faqs = kw.backfill_faqs((), ["does aliexpress charge vat"], None)
    assert len(faqs) == 1
    answer = faqs[0]["answer"]
    assert "None" not in answer
    assert "into most African countries" in answer


def test_backfill_faqs_with_country_names_it():
    faqs = kw.backfill_faqs((), ["does aliexpress charge vat"], "Kenya")
    assert "into Kenya" in faqs[0]["answer"]
