"""Article generation pipeline.

Modules:
- prompts:   system/user prompt templates (niche + JSON contract).
- keywords:  assembles the article's tax context for the prompt.
- writer:    runs the agent and parses/validates the JSON draft.

Every stage takes the article's scope as up to three optional axes — country,
category, provider — so a marketplace post with no country flows through the
same pipeline. See `models.ArticleContext`.
"""
