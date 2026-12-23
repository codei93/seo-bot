# A site's API endpoint

The bot never writes to a site's database directly. Each site exposes one HTTP
endpoint that accepts a finished post and saves it. `app/publish.py` builds the
payload and sends it; this doc is the contract a new site's endpoint must meet.

## Request

```
POST <the site's api_url database column, or the SLUG_API_URL override>
Authorization: Bearer <the site row's api_token>
Content-Type: application/json
Idempotency-Key: <stable per keyword+site — safe to use for dedup>

{
  "title": "Electronics Import Duty in Kenya",
  "slug": "electronics-import-duty-in-kenya",
  "content": "> **Quick answer:** ...\n\n## Intro\n...",
  "meta_description": "How duty, VAT and levies apply to electronics imports into Kenya.",
  "tldr": "Electronics imports into Kenya attract duty plus VAT.",
  "faqs": [
    { "question": "Do I pay VAT on electronics imports?", "answer": "Yes — ..." }
  ],
  "cover_image_url": "https://images.unsplash.com/...",
  "author": "DutyBridge",
  "read_time_mins": 6,
  "keyword": "Kenya electronics import duty",
  "secondary_keywords": ["electronics VAT Kenya", "Kenya customs electronics"],
  "scope": { "country": "ke", "category": "electronics" }
}
```

The bearer token is configured per site in the bot's own database as
`sites.api_token` (never in `.env`). `<SLUG>` in the endpoint override
`<SLUG>_API_URL` is the site's slug, upper-cased with non-alphanumerics turned
to `_` (`dutypricing` → `DUTYPRICING`, `my-site` → `MY_SITE`).

Notes:

- **`scope`** keys are the entity keys from the site's own `data.json` (see
  [`site-data.md`](site-data.md)) — `{"country": "ke", ...}`, never a database
  UUID. The endpoint maps these to its own records however it stores them.
  Only the axes that apply to this post are present.
- **`content`** already has the TL;DR folded in as a leading blockquote, so a
  site that just renders Markdown needs no extra logic. `tldr` is also sent
  separately for a site that wants to render it on its own.
- **There is no publish flag.** The endpoint must always save the post
  unpublished; nothing in the payload can make it go live.
- **`faqs`** is always a list (possibly empty), never null.

## Response

| Status | Meaning | Bot's behaviour |
| --- | --- | --- |
| `200` / `201` | Saved. Body `{"url": "..."}` is reported to the operator; `url` is optional. | reported as `created` |
| `409` | A post with this slug already exists. | reported as `skipped-duplicate`, not an error |
| `401` / `403` | Bad or missing token. | reported as `failed` immediately, no retry |
| `429` or `5xx` | Transient — rate-limited, or the site is briefly unavailable. | retried with backoff (3 attempts by default) |
| any other `4xx` | Rejected (e.g. an unrecognised `scope` key). Include a short message in the body; it is shown to the operator. | reported as `failed`, no retry |

## Responsibilities split

**The bot** validates the draft (category is one the site carries, at least one
scope axis is set), assembles the payload, and retries transient failures.

**The site** maps `scope` keys to its own records, saves the post as a draft,
and — if it caches rendered pages — invalidates that cache once the post is
later published through its own admin UI, not as part of this request.

## Example: a minimal Next.js route (DutyPricing-shaped)

```ts
// app/api/blog-posts/route.ts
export async function POST(req: Request) {
  const token = req.headers.get("authorization")?.replace("Bearer ", "");
  if (token !== process.env.SEO_BOT_API_TOKEN) {
    return new Response(null, { status: 401 });
  }
  const body = await req.json();

  const { data: existing } = await supabase
    .from("blog_posts").select("id").eq("slug", body.slug).maybeSingle();
  if (existing) return Response.json({ error: "duplicate slug" }, { status: 409 });

  const { data: post, error } = await supabase.from("blog_posts").insert({
    title: body.title,
    slug: body.slug,
    content: body.content,
    meta_description: body.meta_description,
    cover_image_url: body.cover_image_url,
    author: body.author,
    read_time_mins: body.read_time_mins,
    faqs: body.faqs,
    is_published: false,          // always — the bot never sets this
    country_id: await resolveCountryIdByCode(body.scope.country),
    category_id: await resolveCategoryIdBySlug(body.scope.category),
    provider_id: await resolveProviderIdBySlug(body.scope.provider),
  }).select("slug").single();

  if (error) return Response.json({ error: error.message }, { status: 422 });
  return Response.json({ url: `https://dutypricing.com/en/blog/${post.slug}` }, { status: 201 });
}
```

A site with no API of its own yet can start even simpler: an endpoint that just
appends the payload to a file or a queue, so the bot can run while the real
integration is built.
