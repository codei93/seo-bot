# A site's `data.json`

This is the one uniform way every site — DutyPricing included — gives the bot
its facts before a word is written. The bot reads `sites/<id>/data.json` the
same way for every site; `app/facts.py` is the only code that parses it.

**Anything not in this file is not a fact the bot may state.** If a number isn't
here, the model is told not to invent it.

## Shape

```json
{
  "schema": 1,
  "site": "dutypricing",
  "generated_at": "2026-12-12T08:00:00+00:00",
  "axes": {
    "country":  [
      {
        "key": "ke",
        "name": "Kenya",
        "attrs": { "code": "KE", "currency_code": "KES", "de_minimis_usd": 100 }
      }
    ],
    "category": [{ "key": "electronics", "name": "Electronics" }],
    "provider": [
      { "key": "aliexpress", "name": "AliExpress", "attrs": { "url": "https://www.aliexpress.com" } }
    ]
  },
  "facts": [
    {
      "scope": { "country": "ke", "category": "electronics" },
      "label": "Electronics",
      "text": "25% import duty, 16% VAT, 0% excise, 0% levy",
      "source": "DutyPricing database (tax_rates)",
      "updated": "2026-12-12"
    }
  ],
  "posts": [
    {
      "slug": "kenya-electronics-duty",
      "title": "Electronics import duty in Kenya",
      "url": "https://dutypricing.com/en/blog/kenya-electronics-duty",
      "scope": { "country": "ke" },
      "published_at": "2026-11-01T00:00:00+00:00"
    }
  ]
}
```

## Fields

- **`schema`** — always `1` right now. The bot refuses a file with any other
  value rather than guess at a format it doesn't understand.
- **`site`** — must match the site's id if present; a safety check against
  pointing one site's `data.json` at another.
- **`generated_at`** — ISO timestamp. The bot warns (never errors) when this is
  more than 30 days old, since rates and posts may have changed.
- **`axes`** — the named things a post can be about. DutyPricing uses `country`,
  `category` and `provider`; another site can use whatever axes make sense for
  it, or none. Every entity needs a `key` (stable, used as the "scope" sent to
  the site's API — see [`site-api.md`](site-api.md)) and a `name` (for prose).
  `attrs` is free-form extra data (currency, a URL, a description).
- **`facts`** — statements the article may quote. `scope` maps axis names to
  entity keys; `{}` means "applies to every post". `source` and `updated` are
  for your own tracking and so a human reviewer can judge freshness — they are
  not shown to the model. Multiple facts can share a scope (e.g. one line per
  category under one country).
- **`posts`** — the site's already-published posts, used for internal "related
  posts" links. Needs at least `slug`, `title` and `url`.

## Who writes it

- **A site with a database** (DutyPricing): generate it with an exporter. See
  `python -m app.export_data --site dutypricing` and `app/export_data.py`.
  Re-run it whenever rates change or new posts go live.
- **A site without one**: write it by hand. `axes` can be empty; give each fact
  a `{}` scope if it applies everywhere, or scope it to whatever the site's
  axes are (e.g. `{"product": "widget-9000"}`).

## Validation

`app/facts.py` rejects a malformed file with a specific error rather than
silently dropping bad data: an unknown schema version, a scope that names an
axis key the file doesn't declare, a duplicate entity key, a fact or post
missing a required field. Fix the file and re-run; nothing partially loads.
