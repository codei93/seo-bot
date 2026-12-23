# UI Tokens

## Not Applicable

SEO Bot is a backend/CLI Python application. It has no browser UI, frontend
framework, CSS pipeline, design system, colour tokens, typography scale, or
Tailwind configuration.

These rules therefore do not apply to this repository:

- No hardcoded hex values or Tailwind colour utilities.
- No design-token files or `@theme` blocks.
- No visual component styling.

## Output Presentation

The bot's output is Markdown article content delivered to a target site's API.
Presentation details such as the leading quick-answer blockquote and Markdown
headings are generation/contract rules owned by `app/publish.py`,
`app/generation/prompts.py`, and `context/architecture.md`; how that Markdown is
rendered is the target site's responsibility.

If a future admin or monitoring UI is added to this repository, define its
design tokens and update this file before building components. Do not copy
DutyPricing's UI tokens into this backend project.
