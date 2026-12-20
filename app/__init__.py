"""SEO blog bot package.

Package layout:

app/__init__.py          Package root
app/models.py             Domain types (Country, Category, Provider, TaxRate, Draft, …)
app/store.py              The bot's own database (sites, site_references, keywords)
app/sites.py              Site profile, loaded from `store` (identity, voice, links, vocab)
app/facts.py              A site's facts file: uniform schema, loading, lookup
app/ledger.py             Per-site keyword ledger (checked before any generation work)
app/remote_file.py        Fetch a local-or-remote file's text (facts/reference files)
app/publish.py            Draft assembly + POST to the site's API (always a draft)
app/export_data.py        DutyPricing's Supabase -> its facts file
app/seed_site.py          Load a site.json-shaped file (+ references) into the database
app/db.py                 DutyPricing's Supabase client (read-only; export_data.py only)
app/clients/              External API clients
  __init__.py
  llm.py                  Provider-agnostic LLM client (fallback chain per stage)
  unsplash.py             Unsplash cover-image lookup
app/generation/           Article generation pipeline
  __init__.py
  prompts.py              System/user prompt templates
  keywords.py             Keyword cluster + per-country tax context builder
  research.py             Competitor research (OpenClaw web_search + web_fetch)
  writer.py                Agent runner + JSON draft extraction/validation
  quality.py               Post-write quality checks + auto-fix
  links.py                 Internal/external link building and validation
  references.py            Brand-voice reference file loader
"""
