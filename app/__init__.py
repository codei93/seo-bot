"""DutyBridge SEO bot package.

Package layout:

app/__init__.py          Package root
app/models.py            Domain types (Country, Category, Provider, TaxRate, Draft, …)
app/db.py                Supabase client + CRUD helpers
app/publish.py           Draft assembly, dedup, DB insert, cache revalidation
app/clients/             External API clients
  __init__.py
  llm.py                 Provider-agnostic LLM client (fallback chain per stage)
  unsplash.py            Unsplash cover-image lookup
app/generation/          Article generation pipeline
  __init__.py
  prompts.py             System/user prompt templates
  keywords.py            Per-country tax context builder
  writer.py              Agent runner + JSON draft extraction/validation
"""
