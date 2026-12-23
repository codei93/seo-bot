# UI Rules

## Not Applicable

SEO Bot has no user interface, frontend routes, component library, or browser
bundle. There are no shadcn components, Tailwind classes, responsive layout
rules, or client-side state to follow in this repository.

## Relevant Output Rules Instead

The bot produces Markdown for a target site to render:

- The TL;DR/quick answer is folded into the body as a leading blockquote, while
  also being sent as a separate `tldr` field.
- Article structure, FAQs, headings, and links are validated by the generation
  pipeline; sampled links are restricted to the site's allow-listed URLs.
- The target site owns page layout, navigation, ads, and visual rendering.

## If a UI Is Added Later

Create a dedicated UI workflow and update `ui-tokens.md`, `ui-rules.md`, and
`ui-registry.md` before implementing any frontend code. Until then, leave these
files marked not applicable; do not import DutyPricing's Next.js/Tailwind rules
into this Python project.
