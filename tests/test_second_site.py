"""Step 6: a second, real site — not a synthetic test fixture.

`uploads/cleartariff/` is a genuine second site, onboarded the documented way
(`app/seed_site.py` against its committed `site.json` + `references/`), in the
same tax/duty niche as DutyPricing but a deliberately different shape: a U.S.
import-tariff estimator where the "country" axis means *country of origin*
rather than destination, different charge names entirely (duty/MPF/HMF, no
VAT), a hand-maintained facts file (no exporter), and its own URL layout,
voice, and reference content — written independently, not copied from
DutyPricing's.

These tests seed the real committed files (not inline test dicts) and run the
real pipeline against them, proving the architecture generalizes with zero
code changes — only data.

The rate figures in `uploads/cleartariff/data.json` are illustrative and
hand-picked for this demo; they are not researched, current U.S. tariff rates
and must not be treated as such.
"""

import json
from pathlib import Path

import pytest

from app import ledger as ledger_mod
from app import seed_site, store
from app.clients import llm
from app.facts import load_data
from app.generation.references import refs_for
from app.sites import SiteError, list_sites, load_site, resolve_site

CLEARTARIFF_DIR = Path("uploads/cleartariff")


def _engine():
    engine = store.make_engine("sqlite:///:memory:")
    store.ensure_schema(engine)
    return engine


def _seed_cleartariff(engine):
    return seed_site.seed(
        engine, CLEARTARIFF_DIR / "site.json",
        references_dir=CLEARTARIFF_DIR / "references",
        about_file_path=str((CLEARTARIFF_DIR / "data.json").resolve()),
        api_token="test-token",
    )


def _seed_dutypricing(engine, about_file_path=""):
    return seed_site.seed(
        engine, Path("uploads/dutypricing/site.json"),
        references_dir=Path("uploads/dutypricing/references"),
        about_file_path=about_file_path,
    )


# ── Loading the real committed site ──────────────────────────────────────────


def test_cleartariff_seeds_and_loads_with_its_own_shape():
    engine = _engine()
    slug = _seed_cleartariff(engine)
    site = load_site(engine, slug)

    assert site.name == "ClearTariff"
    assert site.base_url == "https://cleartariff.com"
    assert site.post_url("x") == "https://cleartariff.com/guides/x"          # not /blog/
    assert site.blog_url() == "https://cleartariff.com/guides"
    assert site.page_link("country", "cn", "China") == (
        "https://cleartariff.com/origin/cn", "importing from China",         # not /{key} -> /ke style
    )
    assert site.cta == "the ClearTariff estimator"


def test_cleartariff_has_its_own_vocab_not_dutypricings():
    site = load_site(_engine_with_cleartariff(), "cleartariff")
    v = site.vocab
    assert v.charge_names == ("duty", "MPF", "HMF")        # no VAT/excise/levy at all
    assert v.rate_noun == "tariff rates"
    assert v.threshold_label == "Section 321 de-minimis"
    assert v.no_threshold_label == "no de-minimis exemption"
    assert v.charge_list == "duty, MPF or HMF"


def _engine_with_cleartariff():
    engine = _engine()
    _seed_cleartariff(engine)
    return engine


def test_cleartariff_facts_file_parses_with_origin_countries_and_own_providers():
    site = load_site(_engine_with_cleartariff(), "cleartariff")
    data = load_data(site)
    assert [c.name for c in data.countries()] == ["China", "Vietnam", "Mexico"]
    assert [c.name for c in data.providers()] == ["AliExpress", "Temu"]
    cn_electronics = data.facts_for({"country": "cn", "category": "electronics"}, exact=True)
    assert "25% Section 301 tariff" in cn_electronics[0].text
    assert "0.3464% MPF" in cn_electronics[0].text


def test_cleartariff_references_are_its_own_not_dutypricings():
    site = load_site(_engine_with_cleartariff(), "cleartariff")
    refs = refs_for(site)
    banned = refs.banned_words()
    assert "unlock" in banned          # shares some universal AI-copy tells
    assert "hassle-free" in banned     # its own addition, not in DutyPricing's list
    facts = refs.brand_facts()
    assert "United States" in facts
    assert "DutyPricing" not in facts
    assert "African" not in facts


# ── Two real sites coexisting ─────────────────────────────────────────────────


def test_both_real_sites_coexist_in_one_database():
    engine = _engine()
    _seed_dutypricing(engine)
    _seed_cleartariff(engine)
    assert list_sites(engine) == ["cleartariff", "dutypricing"]

    with pytest.raises(SiteError, match="pass --site"):
        resolve_site(engine, None)

    assert resolve_site(engine, "cleartariff").name == "ClearTariff"
    assert resolve_site(engine, "dutypricing").name == "DutyPricing"


def test_loading_one_site_never_leaks_fields_from_the_other():
    engine = _engine()
    _seed_dutypricing(engine)
    _seed_cleartariff(engine)
    ct = load_site(engine, "cleartariff")
    dp = load_site(engine, "dutypricing")
    assert ct.base_url != dp.base_url
    assert ct.vocab.charge_names != dp.vocab.charge_names
    assert ct.reference_paths != dp.reference_paths
    assert set(ct.reference_paths.values()).isdisjoint(dp.reference_paths.values())


def test_keyword_ledgers_are_isolated_between_the_two_real_sites():
    engine = _engine()
    _seed_dutypricing(engine)
    _seed_cleartariff(engine)
    ledger_mod.load_ledger(engine, "dutypricing").record(
        "china electronics tariff", (), "https://dutypricing.com/en/blog/x"
    )
    ct_ledger = ledger_mod.load_ledger(engine, "cleartariff")
    assert ct_ledger.conflicts("china electronics tariff") == []
    assert len(ct_ledger) == 0


# ── The real pipeline, end to end, for the real site ─────────────────────────


_DRAFT = {
    "title": "Section 301 Tariff on Electronics From China: What You'll Actually Pay",
    "meta_description": (
        "Section 301 tariff on electronics from China: what US importers pay in "
        "duty, MPF and HMF, with a worked landed-cost example and clearance tips."
    ),
    "content": (
        "## Section 301 Tariff on Electronics From China: What You'll Actually Pay\n\n"
        + "word " * 950
    ),
    "category": "Electronics",
    "image_query": "cargo ship container port",
    "tldr": (
        "Section 301 tariff on electronics from China adds duty, MPF and HMF "
        "to US imports."
    ),
    "keyword_cluster": [
        "china electronics tariff", "section 301 electronics",
        "us import duty china electronics", "mpf hmf china",
    ],
    "faqs": [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(6)],
}

_ALIEXPRESS_DRAFT = dict(
    _DRAFT,
    title="Does AliExpress Charge Import Duty on US Orders in 2026?",
    meta_description=(
        "Does AliExpress charge import duty on US orders? See when customs fees, "
        "Section 301 tariffs, MPF and HMF apply, plus a landed-cost example."
    ),
    content=(
        "## Does AliExpress Charge Import Duty on US Orders in 2026?\n\n"
        + "word " * 950
    ),
    tldr=(
        "Does AliExpress charge import duty on US orders? Sometimes customs, "
        "tariffs and fees apply on delivery."
    ),
)


@pytest.fixture
def real_cleartariff_run(tmp_path, monkeypatch):
    """The actual committed uploads/cleartariff/ files, seeded into a temp DB,
    with the model/cover/API mocked. main() creates its own engine per call,
    so (as in test_main_flow.py) a file-backed SQLite DB is used, not :memory:.
    """
    import main as main_mod
    from app import publish as publish_mod

    db_url = f"sqlite:///{tmp_path / 'bot.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    engine = store.make_engine(db_url)
    store.ensure_schema(engine)
    _seed_cleartariff(engine)
    monkeypatch.delenv("CLEARTARIFF_API_URL", raising=False)

    rec = {"prompts": [], "posts": [], "llm_calls": 0}

    def _chat(cfg, messages, **kw):
        rec["llm_calls"] += 1
        if kw.get("stage") == "research":
            raise llm.LLMError("no search in tests")
        rec["prompts"].append(messages[0]["content"])
        if "Does AliExpress charge import duty on US orders" in messages[0]["content"]:
            return json.dumps(_ALIEXPRESS_DRAFT)
        return json.dumps(_DRAFT)

    def _post(url, json=None, headers=None, timeout=None):
        class _Resp:
            status_code = 201
            text = ""
            headers = {}

            def json(self):
                return {"url": "https://cleartariff.com/guides/china-electronics-smoke-test"}

        rec["posts"].append({"url": url, "json": json, "headers": headers})
        return _Resp()

    monkeypatch.setattr(llm, "chat", _chat)
    monkeypatch.setattr(main_mod.unsplash, "fetch_cover", lambda cfg, *q: "https://img.test/c.jpg")
    monkeypatch.setattr(publish_mod.requests, "post", _post)
    return rec


def test_real_cleartariff_country_post_runs_end_to_end(real_cleartariff_run):
    import main as main_mod

    rc = main_mod.main([
        "--site", "cleartariff",
        "--keyword", "Section 301 tariff on electronics from China",
        "--country", "CN", "--category", "Electronics",
    ])
    assert rc == 0
    assert len(real_cleartariff_run["posts"]) == 1
    sent = real_cleartariff_run["posts"][0]
    assert sent["url"] == "https://cleartariff.com/api/posts"
    assert sent["json"]["scope"] == {"country": "cn", "category": "electronics"}
    assert sent["json"]["author"] == "ClearTariff Team"


def test_real_cleartariff_prompt_has_no_dutypricing_leakage(real_cleartariff_run):
    import main as main_mod

    main_mod.main([
        "--site", "cleartariff",
        "--keyword", "Section 301 tariff on electronics from China",
        "--country", "CN", "--category", "Electronics",
    ])
    prompt = real_cleartariff_run["prompts"][0]
    assert "ClearTariff's database" in prompt
    assert "MPF" in prompt and "HMF" in prompt and "Section 301" in prompt
    assert "25% Section 301 tariff" in prompt         # the real supplied rate
    assert "DutyPricing" not in prompt
    assert "VAT" not in prompt
    assert "landed-cost formula" in prompt or "landed cost" in prompt


def test_real_cleartariff_provider_only_post_uses_its_own_providers(real_cleartariff_run):
    """Proves the provider axis isn't hardcoded to DutyPricing's provider list either.

    The shared `_DRAFT` fixture volunteers "Electronics" as its category, which
    is a real ClearTariff category — so per `publish_draft`'s documented
    behaviour for an unscoped post, it's kept alongside the provider rather
    than dropped. What this test actually pins is that `provider.id` resolves
    to "aliexpress" (ClearTariff's own provider key), not a DutyPricing one.
    """
    import main as main_mod

    rc = main_mod.main([
        "--site", "cleartariff",
        "--keyword", "Does AliExpress charge import duty on US orders",
        "--provider", "AliExpress",
    ])
    assert rc == 0
    sent = real_cleartariff_run["posts"][0]
    assert sent["json"]["scope"]["provider"] == "aliexpress"
