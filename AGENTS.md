# Read Before Anything Else

Read in this exact order before any implementation:

1. context/project-overview.md
2. context/architecture.md
3. context/ui-tokens.md
4. context/ui-rules.md
5. context/ui-registry.md
6. context/code-standards.md
7. context/library-docs.md
8. context/build-plan.md
9. context/progress-tracker.md


# Rules That Never Change

- Never use hardcoded hex values or raw Tailwind color classes
- Update `progress-tracker.md` and `ui-registry.md` after every feature
- Before any third party library — load its installed skill first, then read `context/library-docs.md` for project-specific rules
- If the same problem persists after one corrective prompt — stop immediately and run `/recover`

# Available Skills

- `seo-audit` — Audit and diagnose technical, on-page, and content SEO issues.
- `ai-seo` — Optimize content for AI search visibility, citations, and recommendations (AEO/GEO).
- `llm-evaluation` — Evaluate prompts and models and detect output regressions.
- `python-testing-patterns` — Write robust pytest tests with fixtures, mocking, and TDD patterns.
- `api-security-review` — Review API code against the OWASP API Security Top 10.
- `prompt-injection-test` — Test LLM-integrated paths for prompt-injection and indirect-injection risks.
- `find-skills` — Discover and install additional skills when an existing skill does not cover a task.
