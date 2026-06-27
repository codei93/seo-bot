# Keyword Consistency Plan

Ensure the same keyword appears in all three elements (title tag, h1, first body paragraph) on every page.

## Title Format

Page titles (set in `generateMetadata`) use just the keyword.

The layout template appends `| DutyPricing` automatically, so the final `<title>` renders as:
`[keyword] | DutyPricing`

Example: `how much will it really cost to import? | DutyPricing`

## Per-Page Plan

### 1. Homepage — `/[lang]`
**Keyword**: `how much will it really cost to import?`

| Element | Key | Current | New |
|---|---|---|---|
| Title | `meta.home.title` | `Customs Duty & Import Tax Calculator for Africa` | `how much will it really cost to import?` |
| H1 | `home.heroBefore` | (three-part split with `<em>`) | `How much will it really cost to import?` |
| First `<p>` | `home.heroSubtitle` | `Paste any product link...` | `How much will it really cost to import? Paste any product link or search a product to see your full duty breakdown instantly` |

**Page change**: Flatten three-part h1 to single value, remove `<em>` wrapper.

### 2. About — `/[lang]/about`
**Keyword**: `free import duty calculator`

| Element | Key | Current | New |
|---|---|---|---|
| Title | `meta.about.title` | `About` | `free import duty calculator` |
| H1 | `about.title` | `About DutyPricing` | `About DutyPricing — Free Import Duty Calculator` |
| First `<p>` | `about.p1` | `DutyPricing is a free import duty calculator...` | ✅ Already contains keyword |

**Page change**: None (dictionary only).

### 3. Blog Index — `/[lang]/blog`
**Keyword**: `import duty guides`

| Element | Key | Current | New |
|---|---|---|---|
| Title | `meta.blog.title` | `Blog` | `import duty guides` |
| H1 | `blog.title` | `Import Guides & Duty Updates` | `Import Duty Guides & Updates` |
| First `<p>` | `blog.subtitle` (new) | *(none)* | `Browse our import duty guides for customs taxes, shopping tips, and rate updates across every African country.` |

**Page change**: Add `<p>{t.blog.subtitle}</p>` between h1 and `<HydrationBoundary>`.

### 4. Country Page — `/[lang]/[country]`
**Keyword**: `{country} import duty calculator` (e.g. `Kenya import duty calculator`)

| Element | Key | Current | New |
|---|---|---|---|
| Title | `meta.country.title` | `{country} Import Duty & Customs Tax Calculator` | `{country} import duty calculator` |
| H1 | `country.heroTitle` (new) | `{country.name}` (just country name) | `{country} Import Duty Calculator` |
| First `<p>` | `country.subtitle` | `Import Duty & Customs Calculator for {country}` | `Use our {country} import duty calculator to estimate customs taxes for {country} instantly.` |

**Page change**: Change h1 from `{country.name}` to `format(t.country.heroTitle, { country: country.name })`.

### 5. Blog Article — `/[lang]/blog/[slug]`
**Keyword**: per-article (dynamic from DB)

No changes — title and h1 already match (`post.title`). First paragraph is dynamic Markdown; keyword inclusion is editorial.

## Files to Change

| File | Keys/Sections to Change |
|---|---|
| `src/lib/i18n/dictionaries/en.json` | `meta.home.title`, `home.heroBefore`, `home.heroEm`, `home.heroAfter`, `home.heroSubtitle`, `meta.about.title`, `about.title`, `meta.blog.title`, `blog.title`, +`blog.subtitle`, `meta.country.title`, `country.subtitle`, +`country.heroTitle` |
| `src/lib/i18n/dictionaries/fr.json` | Same keys, French |
| `src/lib/i18n/dictionaries/ar.json` | Same keys, Arabic |
| `src/app/[lang]/(site)/page.tsx` | Flatten h1 structure |
| `src/app/[lang]/(site)/blog/page.tsx` | Add subtitle `<p>` |
| `src/app/[lang]/(site)/[country]/page.tsx` | Use `t.country.heroTitle` for h1 |

## Keyword Verification Table (case-insensitive match)

| Page | Keyword | In Title? | In H1? | In First Body? |
|---|---|---|---|---|
| Homepage | `how much will it really cost to import?` | ✅ | ✅ | ✅ |
| About | `free import duty calculator` | ✅ | ✅ | ✅ |
| Blog | `import duty guides` | ✅ | ✅ | ✅ |
| Country | `{country} import duty calculator` | ✅ | ✅ | ✅ |
| Blog Article | *(dynamic)* | ✅ (same as h1) | ✅ (same as title) | ❓ (editorial) |
