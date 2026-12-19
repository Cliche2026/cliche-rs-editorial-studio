# Cliché Editorial Studio: progress

Updated: 2026-12-10. Architecture: approved proposal (Claude Doc CSemDyLxcM7Wd5x6x54yMN).

## Status in one line
The whole system runs end to end in **test mode**: 9 operational agents plus 2 registered but disabled (Commercial, Affiliate), DB-enforced approval and publishing gate, dashboard (Serbian Latin / English), n8n workflows, and deploy files. **No live integration is connected or verified yet.** Every external call (AI, WordPress, Meta, Canva, GA4/GSC, Telegram) is simulated and labelled `[TEST]` / `SIMULACIJA` until credentials are added and the owner switches that integration to live.

## Done (tested here)
| Area | What works | Verified by |
|---|---|---|
| Infra / DB | Postgres 16 + pgvector, migrations 001–004, idempotent seed | migrate + seed run twice |
| Auth / roles | bcrypt + TOTP 2FA + JWT; owner (approves, live, budget) vs admin (technical, cannot approve) vs editor vs viewer | test_api.py, test_gate.py |
| Approval gate | approval bound to exact content hash (text + images / post); any edit invalidates it; publishing only through `claim_publication_job`; one open job and one publication per channel+content; `unknown` outcome never auto-retried, only reconciled | test_gate.py (14 tests) |
| Agent runtime | versioned instructions, rollback, pause/disable, daily limit, per-agent budget with reservation, KB retrieval, untrusted-data wrapping, JSON schema + repair, cost events | test_pipeline.py |
| Agents (9) | Trend, Editor-in-Chief, Writer, Horoscope (real ephemeris), QC & SEO (+ deterministic checks), Designer (Pillow templates; Canva Autofill adapter), Web Publisher, Social, Growth & Analytics | full simulated day: topics → plan → articles → QC → visuals → social → awaiting approval → approve → publish (simulated) |
| Agent page | run now, test, preview, edit instructions (new version), provider/model, compare models, data sources, schedule, daily limit, budget, history, performance, feedback, versions, rollback, enable/pause | dashboard + API tests |
| Budget | EUR 40 limit, fixed costs counted, normal/economy/critical/blocked levels, per-agent budgets, missing price ⇒ paid call blocked | test_pipeline.py |
| Dashboard | 14 pages, mobile layout, approval preview/edit/approve/reject/revision/schedule, social previews, calendar, analytics, costs, settings (integrations, users, 2FA, audit) | `npm run build` clean; screenshots desktop + mobile, no console errors |
| n8n | 8 workflow exports (dispatcher, production, publishing, budget, feedback, archive, manual full day, error handler), HMAC-signed, idempotent | test_n8n_exports.py; signing JS executed in Node against the API (signed call 200, retry = duplicate, tampered = 401) |
| Deploy | Dockerfile, docker-compose (Postgres+pgvector, API, n8n, Caddy, nightly backups), .env.example, WordPress helper plugin | compose YAML parsed; **image build not run** (no Docker daemon in dev container) |

Tests: `cd api && ../.venv/bin/python -m pytest -q tests` → 111 passed (2026-12-12), no network needed (feeds are faked in tests). Dashboard: `cd web && npm test` (markdown sanitizing) and `npm run build`.

## Simulated, not live (needs credentials + owner OK)
| Integration | Needed from Cliché | Notes |
|---|---|---|
| OpenAI (text, images, embeddings) | API key on a Cliché-owned account, spending limit set in OpenAI | prices verified 2026-12-09; first live call needs owner OK |
| WordPress | dedicated Author user + application password; helper plugin on a **staging copy** first | plugin must not go on live site without explicit OK |
| Meta (IG + FB) | Meta app, Page + IG Business link, long-lived Page token with publish + insights scopes | |
| TikTok | App on developers.tiktok.com with Login Kit + Content Posting API (scopes user.info.basic, video.upload, video.publish), redirect `/api/integrations/tiktok/callback`, TIKTOK_CLIENT_KEY/SECRET in .env, then "Poveži TikTok nalog" in Podešavanja; studio domain verified in the TikTok portal (PULL_FROM_URL). Default post_mode MEDIA_UPLOAD = post lands in the TikTok inbox, owner adds sound and posts; DIRECT_POST only after TikTok audits the app (unaudited = private only) | |
| Canva | App in canva.com/developers/apps ("Anyone on Canva"; team-only needs Enterprise), Canva REST APIs on, scopes listed in Visuals → Canva, redirect `/api/integrations/canva/callback`, client id/secret in .env, MFA on; 8 brand templates already made in the owner's Canva (folder "Cliché Studio šabloni", 2026-12-11; IDs in `api/app/seed.py` CANVA_BRAND_TEMPLATES; fields KICKER, TITLE, IMAGE, plus BODY on carousel/story/horoscope). **Only the Designer agent may call Canva (owner decision 2026-12-10; enforced in adapter + test).** The Claude chat Canva connector cannot be used by the deployed app | Autofill + brand templates are available on Canva Pro per canva.dev (account needs MFA). Programmatic templates are the fallback |
| GA4 + Search Console | service account JSON, added to GA4 property and GSC | |
| Telegram (notifications) | bot token + chat id | optional; dashboard notifications work without it |
| Hosting | VPS (≈ €7/month) + DNS for studio.cliche.rs and n8n.studio.cliche.rs | Supabase optional instead of bundled Postgres |

## Known issues / limits
- Dev container blocks RSS hosts and cliche.rs, so feeds and the archive import were only tested with simulated items.
- Live adapters are written to the official API docs but have never made a real call.
- Docker image build and the compose stack were not run here.
- Brand fonts and logo not yet in `brand/` (renderer falls back to DejaVu).
- Agent instructions are first drafts in Serbian; owner is expected to refine them in the dashboard (versioned).

## Remaining
1. Deploy on Cliché VPS, run E2E in test mode there.
2. Add credentials one integration at a time; check connection from Settings; owner switches to live (needs 2FA).
3. Staging WordPress test of the helper plugin and first real publish.
4. Brand fonts/logo. Canva brand templates: done 2026-12-11 (8 templates, autofill tested on the carousel).
5. Refine agent instructions with the owner's feedback.

## Code review fixes N01–N07 (2026-12-12, migration 010)
- N01 dashboard markdown goes through DOMPurify allow-list (`web/src/markdown.ts`); test `web/test/markdown.test.mjs`.
- N02 each paid call reserves its full maximum (output limit + reasoning headroom); a schema repair call needs its own reservation or stops with a reason; an agent's held reservations count against its cap; incomplete / non-JSON answers are still charged. `tests/test_budget_reservation.py`.
- N03 reconcile has three answers: confirmed published (bound to the media of that container, never simply the newest), confirmed not published (ERROR/EXPIRED → job failed, controlled retry), undecided (IN_PROGRESS/FINISHED → stays unknown, retry blocked).
- N04 Stories publish every approved frame in order; each frame is recorded in `publication_jobs.progress`, a resumed job skips published frames; partial = failed with "n/m kadrova".
- N05 horoscope carousel: cover + 6 cards with 2 signs each (Instagram API max 10); text shortened at a word until it fits.
- N06 rescheduling a pending social job updates job, post and approval in one transaction; started/finished jobs refuse with a message; a time without zone = Belgrade.
- N07 unknown outcome keeps content in 'publishing'; confirmed success after unknown always ends 'published' (also for old rows left 'failed').
- Tests: `tests/test_review_publishing.py` (fake Graph API, no network).

## Second code review fixes (2026-12-12, migrations 011, 012)
- CSP header on every response; dashboard markdown sanitized (N01).
- WordPress: only a post with exactly our `_cliche_studio_key` is ours; another post under our slug stops publishing; QC check `slug_unique` against `wp_archive` and other Studio articles. Helper plugin: key lookup only for `edit_posts` users.
- Instagram: after `media_publish` nothing can turn the job into a failure (permalink is best effort).
- Integration addresses: https + host in `STUDIO_ALLOWED_HOSTS` (.env), checked when saved and when used; settings of a live integration only by the owner (re-stamps authorisation; a new address sends it back to test).
- Model prices need the `budget` permission (owner). AI image without a price is not generated.
- Login: 10 failures per account / 30 per IP in 15 min lock for 15 min (429); a 2FA code works once; editors approving need 2FA.
- Social posts wait (pending, "čeka da članak bude objavljen") until their article is published on the site in the same mode; payload link = the article's real URL; a new slug updates the post link and asks for new approval.
- Going live on WordPress/Meta cancels jobs scheduled in test mode (content stays approved, owner notified to reschedule).
- Scheduler window taken under an advisory lock (no double runs); Canva refresh under a lock (single-use token).
- Production: no /api/docs, 500 without internal text; unknown ids 404; upload max 40 MP checked from the header; feeds only from public addresses (also after redirects).
- Findings 9 and 10 (owner said yes): see "Server hardening" below.

## Third code review + server hardening (2026-12-12, branch claude/server-hardening, no migration)
- Publishing queue: social jobs waiting for their article are not taken by `process_due`, so they can't fill the batch;
  jobs whose article was rejected, or whose mode differs from the website's, are cancelled with the reason (owner notified).
- Login: hard lock per account+IP pair (10 per 15 min, lock 15 min) and per IP (30 per 15 min). Per account only a mild
  limit (100 per hour from any addresses, pause 5 min) and a notice "Mnogo pogrešnih prijava". Old counters cleaned in `budget_check`.
- Facebook: a post with `link_url` is a link post (`POST /{page}/feed` with `message` + `link`). IG Story link stickers are
  not available through the API, so the Social agent no longer writes sticker text.
- WordPress address is checked before the job counts as sent (bad address = definite, retryable failure, not "unknown").
- Runtime: provider construction inside the try, so a broken provider still settles the run and its reservation.
- Errors: every unexpected 500 carries `error_id` (shown in the dashboard as "šifra greške"); `studio.sh errors <šifra>` prints the log entry.
- CSP `img-src 'self' data: blob:`. Login page says "Previše neuspešnih pokušaja…" for 429.
- RSS: the request goes to the IP that was checked (Host header + TLS SNI keep the name), so DNS rebinding can't reach the private network.
- DB roles (finding 9): `studio.sh secure` (once, also part of `install`) creates `studio_app` (API: data only, no TRUNCATE,
  can't touch triggers/functions/rules tables) and `n8n_db` (only the n8n database). Migrations and seed run in the one-shot
  `migrate` service with the database owner; `app.grants` refreshes the app's rights after each migration.
- n8n (finding 9): `N8N_BLOCK_ENV_ACCESS_IN_NODE=true` after `secure`; workflows call the API with the n8n credential
  `clicheStudioCred` (Bearer service token, imported by `studio.sh` from .env), so no key is visible to workflow code.
  This also removes the old signature-on-retry problem.
- Updates (finding 10): the server installs only release tags `v*` (newest by version), never plain main, and waits while a
  publication is being sent. `studio.sh update [tag]` installs a given tag. A merge no longer deploys by itself; a tag does.

## Photos in the text + brand photos (2026-12-12, migration 013, PR #10)
Owner: featured image + 1–3 photos in the text (fashion/beauty 2–3, others 1–2), larger images. Source order by topic
(owner's review of PR 10): official pages of the brand/place (press photos) → free library → AI. Never media sites.
Free library: Pixabay (`PIXABAY_API_KEY`, integration "pixabay" Uživo; Pexels stopped issuing keys, kept as fallback).

Instagram layouts (owner 2026-12-14): feed images = Cliché logo top + category bottom (no title); Reel / short video cover 9:16 = logo top + title bottom (Approvals → Mreže, download; Reels are not auto-published); Story = logo top, category, title, cliche.rs, "Link u bio". Feed post, Story and Reel cover use Canva brand templates made from the owner's own designs (folder "Cliché Studio šabloni": EAHdvff-zAQ feed, EAHdvegfEIY story, EAHdvc0SNUY reel; fields IMAGE/KICKER/TITLE; IG_TEMPLATE_UPGRADES in seed.py). Without a photo, or when Canva is not live, the internal renderer draws the same layout (`style: "ig"`). Real logo: put a transparent `brand/logo.png`, else a "cliché." wordmark is drawn.
Lnk.Bio (migration 016, table bio_links): when an article is published on the site, its link is added at the top of the bio page (Private App, client_credentials). Integration "linkbio": test = recorded only; keep_last 0 = keep all. Failed adds: Podešavanja → Lnk.Bio → "Ponovo pošalji neuspele".
Pixabay terms (checked 2026-12-12): searches cached 24 h (storage cache/pixabay), no hotlinking (photos downloaded and
uploaded to WordPress), credit "Foto: <author> / Pixabay" with link, largeImageURL ≤ 1280 px, 100 requests/min.
- Designer call 1 (plan): `featured_photo`, `brand_pages`, `body_images` (after_heading, source brand|stock|instagram|ai,
  stock_query, image_prompt). Call 2 (pick): the Designer sees low-detail previews of the candidates and picks one per
  slot or "none" (`PICK_SCHEMA`, `run_agent(images=..., schema_override=...)`). Designer daily limit 24 (two calls/text).
- `services/images.py`: brand pages only, `MEDIA_HOSTS` + every RSS source host + the article's source hosts refused
  (pages and photos hosted there); same public-internet checks as RSS; photos ≥ 800 px, ≤ 2000 px JPEG. Pexels search
  (`PEXELS_API_KEY`, integration "pexels" must be Uživo), credit "Foto: <photographer> / Pexels" with link.
- AI: featured `production.ai_quality_featured` (default medium, 1024×1536), text `ai_quality_inline` (default low,
  1536×1024). Reservation at `model_prices` gpt-image-2:low/medium/high (ESTIMATES, not verified on openai.com); recorded
  cost from the usage tokens OpenAI returns × gpt-image-2 token prices.
- Third-party photo: `third_party`, `credit`, `source_url`/`source_page_url`, licence text; badge in Odobravanje/Redakcija
  ("Tuđa fotografija · zvanični sajt" / "Pexels" / "Instagram objava brenda"); "Ukloni sliku" (approval invalidated).
  Not reused on social cards.
- Instagram: saved as Instagram's own `blockquote.instagram-media` (as the old cliche.rs posts do; bare links aren't
  embedded since WP 5.5.2). The Author user can't save `<script>`, so Cliché Studio Helper 1.1.0 enqueues embed.js
  on posts containing one; without it the blockquote is a plain link.
- WordPress: each photo uploaded to media, placed at the end of its section (`images.compose`, same as the preview),
  `<figcaption>` caption + linked source. Featured 1600×900. Missing photos → `articles.meta.visual_note`.

## TikTok channel (2026-12-14, migration 015)
- `publish_channel` gets `tiktok`, its own integration `tiktok` (test mode). Teodora (social) writes title, caption, 3–6 hashtags, 3–6 slides and a video idea; Nina's slides use template `tiktok_photo` (1080×1920, text and logo kept out of TikTok's caption/buttons area). Horoscope reuses the 7 carousel cards.
- Adapter `api/app/adapters/tiktok.py`: photo post (PULL_FROM_URL, JPEG copies), publish_id saved before polling, reconcile by status; FAILED = definite failure, lost answer = unknown (never auto-retried).
- `tiktok_photo` follows the owner's Canva design "Cliche Tik Tok" (DAG_ys6KHPI, folder "Cliché Studio šabloni"): full-screen photo, cliché. logo on top, white capitals + bold category; slides without a photo are black. Drawn by the internal renderer (layout `full_bleed`); no Canva brand template yet (`seed.CANVA_PENDING`): the connector cannot edit those designs.

## Professional photos, 3–4 per text (2026-12-14, migration 018)
Owner: every text gets 3–4 photos (featured + 2–3 in the text; fashion/beauty 3 in the text), professional quality; the
Designer makes a photo itself when no fitting brand or free photo is found.
- No daily AI cap (removed in migration 017); only a blocked monthly budget stops AI. At the economy level AI images
  are always low quality. A text with fewer than 3 photos gets `meta.visual_note` for the owner.
- Designer (Nina) limits raised from the old defaults: 60 jobs a day (was 24), 12 EUR a month (was 4); values the
  owner changed stay.
- At least 2 photos in the text: if the Designer plans fewer, `_missing_bodies` adds AI photos for sections without one.
- Models: GPT Image 2.6 — featured `gpt-image-2.6-sunburst` (1024×1024: the card shows a near-square panel), text
  `gpt-image-2.6-flare` (1536×1024). `production.ai_model_featured` / `ai_model_inline` (gpt-image-* only). gpt-image-2
  is deprecated (shutdown 2027-02-10). `model_prices` rows `<model>` (token prices) and `<model>:low|medium|high`
  (reservation ESTIMATES 0.02 / 0.08 / 0.25 USD); recorded cost from the usage tokens. A retryable error is retried once.
- House style (`images.ai_prompt`): the Designer writes the scene (English, 40–80 words); code adds the look of the
  palette (`PALETTE_LOOK`) and `visual_style` (editorial_photo, still_life, illustration, graphic), framing per role and
  the rules (no text/logos/brands, no real people). Schema: `featured_photo.image_prompt|visual_style`,
  `body_images[].visual_style`, `brand_pages` up to 4. No minItems (horoscopes share the schema).
- Brand pages: structured data (JSON-LD Product/ImageObject images, logos skipped), `<picture><source srcset>`,
  `link rel=image_src`, up to 6 photos a page; press/newsroom/lookbook/campaign/collection pages linked from a named page
  are followed on the same site (`press_links`, 2 per page, MAX_PAGES 6).
- Designer instructions upgraded once on existing servers (AGENT_UPGRADES, note "Profesionalne slike …").

## Humorous weekly horoscope (2026-12-14, builds on "Professional photos")
Owner: the weekly horoscope (Thursday 14:00, for the next week) becomes humorous and themed on what is current on
cliche.rs, with humorous visuals; it replaces the classic weekly. Daily and monthly keep the elegant format and schema.
- `produce_horoscope('weekly')` uses `schemas.HOROSCOPE_WEEKLY` as `schema_override`: `theme` (title, format
  spotlight|all_signs, site_topic, related_url), `spotlight` (3–4 signs), 12 `signs` {general, theme_take, punchline},
  `visual_style` (zivotinje|ilustracija|ljudi, rotated: `visual_style_suggestion`), `visuals` (cover + ≤3 signs,
  English image_prompt, Serbian meme caption). Site topics passed as external data (`_site_topics`): GA4 most-read
  pages (10 days, titles from wp_archive), published posts and texts in production (14 days), topics the owner picked.
  `_clean_weekly` keeps only a related_url from those topics, valid signs, one cover and ≤3 sign images.
- Body: theme section with the spotlight signs (`### Ovan: <title>`), then `## Svih 12 znakova ove nedelje` with each
  sign's take on the theme and punchline, link to the related cliche.rs text, disclaimer. Revisions keep the format.
- Visuals (`design`): AI cover (featured, Sunburst) and sign images (Flare), square, style `images.HOROSCOPE_STYLE`
  (humor_animals / humor_illustration / humor_people), palette look; sign images placed after their section on the web
  and kept as `assets/<id>/sign-<key>.png`. Same budget rules as articles (no daily cap; only the monthly AI budget stops it).
- Instagram: `horoscope_weekly_carousel` — meme cover (template `horoscope_meme`, 1080×1350, caption centred in the top
  panel above the photo; internal renderer only, `INTERNAL_ONLY_TEMPLATES`), a meme card per sign image, then all 12
  signs 2 per card: ≤10 cards. Story and Facebook use the cover photo. Social agent gets `ton: šaljiv`; QC gets a note
  to judge humour and taste. Renderer: `valign: center`, kicker words keep a visible gap.
- Horoscope instructions upgraded once on existing servers (AGENT_UPGRADES "Šaljivi tematski nedeljni horoskop …").

## Deploy (Hostinger VPS KVM 1, Ubuntu 24.04, 201.58.227.93)
Tested locally 2026-12-11 as a full compose stack (Postgres 17 + pgvector, API, n8n 3.5.6, Caddy, backups): login through Caddy,
n8n import + publish of WF00–WF05, timers firing (WF00, WF02 ran on schedule), WF10 full day via n8n (8 signed calls OK), nightly backup OK.
On the server, as root in Hostinger's browser terminal (this cloud environment cannot SSH out):
1. `ssh-keygen -t ed25519 -N "" -C cliche-studio-vps -f /root/.ssh/cliche_studio_deploy && cat /root/.ssh/cliche_studio_deploy.pub` → public line added to GitHub as a read-only deploy key.
2. `git clone -c core.sshCommand="ssh -i /root/.ssh/cliche_studio_deploy -o StrictHostKeyChecking=accept-new" git@github.com:Cliche2026/cliche-rs-editorial-studio.git /opt/cliche-studio && bash /opt/cliche-studio/deploy/studio.sh install studio.cliche.rs`
3. DNS: A record `studio` → 201.58.227.93 at the cliche.rs DNS provider (not Hostinger).
Keys later: `bash /opt/cliche-studio/deploy/studio.sh secret CANVA_CLIENT_ID` (typed hidden, stored only in /opt/cliche-studio/.env, mode 600).
n8n is private (127.0.0.1:5678); reach it with `ssh -L 5678:localhost:5678 root@201.58.227.93` if needed.

## Redakcija (newsroom view), branch claude/project-thread-kek09o
Dashboard page `/redakcija`: the 9 agents as a newsroom team around a table (first names, AI-generated portraits of fictional
people in `web/public/avatars/`, cropped from the owner's Canva image; SVG drawing as fallback). Meeting flow:
"Počni sastanak" → the trend agent's nominated topics with scores → owner ticks topics / adds own → tasks for the Writer → live progress
(who is on what) → presentation slide per article with Odobri / Traži izmene / Odbij (existing approval gate, unchanged).
Reports at the table are built from DB records only (no AI calls). Side panel: give a single agent a task (Writer: article;
Editor-in-Chief: instruction that goes into the next daily plan as `owner_instructions`; others: their run-now action).
Code: `api/app/services/newsroom.py`, `api/app/routers/newsroom.py`, migration 007 (`owner_requests`, `meetings`),
`web/src/pages/Newsroom.tsx`, tests `test_newsroom*.py`.
Presentation (`web/src/pages/NewsroomDeck.tsx`, `GET /api/newsroom/meetings/{id}/presentation`): full-screen, 7 slides: topics with
scores, all visuals, article as it will look on cliche.rs, Instagram/Facebook phone previews, publishing plan (editable times from
`publish_slots`; FB +15 min, IG +1 h, story +3 h), sponsoring proposal (top posts by social+trend score, audience and rough amount;
proposal only, nothing paid or started), decision per article or "Odobri sve i zakaži po planu" (`POST .../approve-all`, normal
approval gate, needs approve + schedule permissions).

## Demo for the owner
`python -m app.demo` runs one full editorial day in test mode against a separate database (use `DATABASE_URL=.../studio_demo`):
trend scan, plan, writing, QC, visuals, social, owner decisions (2 approved, 1 sent back for revision), simulated publishing
and the evening Growth report. Published walkthrough: https://claude.ai/artifact/1iNXAMjwrqbRrBa3ubnJbK

## How to resume development
```
su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D /tmp/pg/data -l /tmp/pg/log -o '-p 5432 -k /tmp/pg' start"
cd api && ../.venv/bin/python -m app.migrate && ../.venv/bin/python -m app.seed --owner-email x --owner-password y
../.venv/bin/uvicorn app.main:app --port 8000      # dashboard served from web/dist
cd ../web && npm run dev                            # or: npm run build
python n8n/build_workflows.py                       # regenerate n8n exports
```

## WordPress connection (2026-12-15, migration 020)
Owner asked to connect cliche.rs. Studio categories now carry the site's category IDs (read from the site's REST API):
Moda 5, Lepota 10, Lifestyle 19, Horoskop 15, Zabava 14, Man's World 26, Zdravlje 25 (under "Zdrav život").
"Proveri vezu" on the WordPress card now reports, read-only: login, rights (publish_posts, upload_files), whether the
Cliché Studio Helper plugin is active (seen through `_cliche_studio_key` in post meta), and Studio categories without a
site category. Steps for the owner:
1. wp-admin → Korisnici → Dodaj novog: user `cliche-studio`, role **Autor** (Author), any address the owner controls.
2. Log in as that user (or edit it as admin) → Profil → Lozinke aplikacija → name "Cliché Studio" → copy the password.
3. On the VPS: `studio.sh secret WP_USERNAME` (cliche-studio) and `studio.sh secret WP_APP_PASSWORD` (the password).
4. Studio → Podešavanja → Integracije → WordPress → Proveri vezu; then Uživo (owner, 2FA). Until then nothing goes to the site.
Optional first-publish safety: set `post_status_on_publish` to `draft` in the card's settings, so the first approved
text lands as a draft in wp-admin; set it back to `publish` after checking how it looks.

### WordPress connected (2026-12-15, live)
- First "Proveri vezu" failures (401 rest_not_logged_in) had one real cause: the application password stored on the
  server was made on another account; `cliche-studio` (ID 16, Author) had none, and WordPress skips application
  passwords entirely while no user has one. Fixed by the owner (new password on cliche-studio).
- Cliché Studio Helper 1.5.0 is active on cliche.rs: idempotency key + Yoast meta, Instagram embed script, credentials
  also accepted from `X-Cliche-Studio-Auth`, application password checked directly before REST authentication if an
  early plugin call left the request as "nobody", and a public read-only `GET /wp-json/cliche-studio/v1/diag`
  (yes/no facts only). "Proveri vezu" detects the plugin through that route (an Author cannot list plugins).
- Never switched off by the Studio: only the owner changes the mode. Hourly `wordpress.keep_alive` (in budget_check)
  logs in; a refused login notifies the owner once (and once when it works again); network errors change nothing.

## Brand and product texts (owner 2026-12-15, migration 023)
- Milica (writer) and Nikola (topics) now centre most texts on brands and their products: named products, short concrete
  descriptions, prices seen on the product page, and links to where they are sold. All proposed topics (owner, same evening:
  "isto tako treba da bude izbor tema") are premium product/brand picks ("5 maskara za ovu zimu", "idealan auto za
  porodicu"), across all categories; each topic lists its brands in the description.
- The writer uses OpenAI web search (`production.writer_web_search`, at most `production.writer_max_searches` = 8 per
  text, $10/1k searches + search tokens, counted in the Budget). Writer monthly limit stays 11 EUR (owner's choice).
- `services/products.py` opens every outside link before the text goes on: working pages stay, 404/missing hosts and media
  sites are removed (words stay), shops that refuse robots stay only if the search really found the page. Products, kept
  links and removed-link notes are in `article_versions.extra`; Approvals shows them under the text. QC treats checked
  product links as known. The Designer reads the product pages first for photos of the products.
- 2026-12-16: owner's EDITORIAL STYLE GUIDE – CLICHE.RS is Milica's instruction text (agents/instructions/content_writer.md):
  lifestyle native articles for a wide audience, brands woven into a story, no catalogue/spec lists, 400–550 words. QC
  checks the same (length 330–650, any ## or ### subheading, low). Nikola: at most one title in three with a number.

## Daily horoscope off (2026-12-15)
Owner: "ugasni dnevni. Napravi sada jedan šaljivi horoskop".
- `settings.production.horoscope_daily` is now honoured (default `false`): `handlers.ensure_horoscope_task` makes no daily
  task while it is off, so neither the plan, the 14:00 schedule nor "Pokreni" create one. Weekly and monthly stay.
- Migration `025_daily_horoscope_off.sql`: sets the switch off, removes the daily entry from the Horoscope agent's schedule,
  cancels pending daily tasks and queues one humorous weekly horoscope (for the coming Monday) that the next tick makes.
- "Pokreni agenta" for Zora and her Redakcija action now make the weekly horoscope ("Napiši šaljivi nedeljni horoskop").
- Tests: `test_daily_horoscope_off.py`; the two tests that exercise daily code switch it on for their run.

## Brand & media library (PR 35, 2026-12-18, migrations 026 + 027) — NOT merged, NOT installed
Owner-approved scope (thread "Analiziraj osnovu za biblioteku brendova"). Additive only: new tables `brands`, `brand_sources`,
`brand_product_pages`, `source_checks`; no existing table or column changes; no photo files stored; network limits unchanged
(production 60 req / 120 MB / 150 s, test 48 req / 120 s, MAX_PAGES 4, 3 rounds). Milica, n8n, Canva, social, publishing untouched.
- Code: `services/brand_library.py` (pure logic: names, URL cleaning, source kinds, trust levels, pauses, ranking),
  `services/brand_store.py` (DB: load, record, first fill), `routers/brands.py` (Vizuali → Brendovi API), `brand_backfill.py` (CLI),
  hooks in `product_sources.py` (memory=None keeps old behaviour), `handlers._collect`, `photo_test.py`, `reset_content.py`.
- Trust (otkriven / verovatan / potvrđen / odbijen), availability (pauses), success counters and rights (default nepoznato,
  owner only) are separate fields. Only the owner confirms/rejects sources, approves sellers, records rights, merges brands, writes the first fill.
- Pauses: photo / page / section / domain; 404 → that page 30 days; 403/CAPTCHA → 7·2^(n−1) days (max 90), domain only after
  3 pages in 2+ sections or the home page; 429 → Retry-After in full (no cap; longer than ~100 years = no end date); robots.txt is checked live and can't be cleared by hand.
- Photo test reads the library and writes only `mode='test'` rows (never pauses, never counters). `reset-content` keeps the library
  and deletes only test rows.
- Tests: `api/tests/test_pr35_brand_library.py` (24); full suite 383 passed.

### Install (only after the owner's OK)
1. Merge PR 35, owner publishes a release (vYYYY.MM.DD-N); the VPS installs it and runs migrations 026 and 027 automatically.
2. Preview the first fill (writes nothing, opens no address): Vizuali → Brendovi → "Početno punjenje" (pilot 10 brands),
   or on the server `docker compose ... exec -T api python -m app.brand_backfill`.
3. Only with the owner's separate OK: "Upiši u biblioteku" (owner account) or `python -m app.brand_backfill --apply`.
### Rollback
- Normal rollback: install the previous release v2026.12.18-2. The four new tables and the library's data STAY (nothing
  reads them); no data is deleted.
- `db/rollback/026_brand_library_down.sql` (removes 026 and 027) is destructive and refuses to run without
  `PGOPTIONS='-c cliche.potvrda_brisanja=BRISEM_BIBLIOTEKU'`: only after the owner's separate OK and a verified backup.

### Review fixes (owner's independent review, 2026-12-18)
- Product pages: one row per page + product + variant (`variant_key`, `volume`); S25+ ≠ S25 (norm reads "+" as "plus");
  a remembered page is reused only when name, identifiers, volume and variant fit, and only as a place to look.
- Merge: preview + confirmation; any conflict (confirmed vs rejected, different rights, different hand-set kinds) stops
  the whole merge; shared sources and pages keep every decision, note and counter; joined rows are kept in the audit log.
- Pauses: "" section only for the real home page (root pages are "/"); a section pause only from two pages of THAT
  section; domain only for the home page or refusals in three sections; Retry-After read as seconds or HTTP date and
  honoured in full; "Probaj ponovo" clears only the chosen source's own pauses, never robots or Retry-After.
- Rights: `valid_until` validated; derived state nepoznato / u proveri / potvrđeno / uskoro ističe (30 days) / isteklo /
  odbijeno; expired rights are red and earn no ranking points; confirmed rights need evidence, licence type, scope,
  platform and use.
- Every production search keeps useful addresses of Milica's already-paid research (local classification, nothing opened).
- A confirmed other domain of the brand is read before a failing host spends the four pages (limits unchanged).
- hreflang = "verovatan" with evidence; a rejected source stays closed on redirects; if the library can't be read only the
  owner's rejections and pauses are used (reported), and with no database the step fails instead of searching blind.
- No token/signature in pause keys, notes, evidence or audit; staff edits are recorded with their role.
- Tests stop before any TRUNCATE unless the database is the isolated `studio_test` (local socket + marker table).

### Second review (owner, 2026-12-18, 6 points)
- Tests: every run creates its OWN new database (`studio_test_<pid>_<random>`) with a secret token in a marker table;
  an existing database is never dropped or reused; at the end only the database carrying the run's token is dropped.
- Product pages: `id_key` (comparable identifiers: GTIN family as 14 digits, MPN); the same page, name and variant with
  contradicting GTINs or MPNs are separate rows, never merged (also on brand merge). SKU is never compared.
- Nina's network: the library gate (owner-rejected source, active page/section/domain pause) is checked before the first
  request and before every redirect hop, so no request (not even robots.txt) reaches such a host. Not cached.
- Secret path segments (after token/sig/key/session…, `name=value`, JWT, long hex/random strings): such addresses are
  never stored; keys, sections and notes carry a one-way fingerprint (`…h<10 hex>`); bare JWT/Bearer/token= in notes masked.
- Migration 027 (idempotent, additive, self-verifying): brings any earlier 026 draft to the final structure (the runner
  skips 026 where it is already recorded). Read-only server check before installing:
  `docker compose ... exec -T db psql -U studio studio -c "select version from schema_migrations where version like '02%'"`
  and `\d brand_product_pages` (expected: no 026 on production until PR 35 is released).
- Retry-After: honoured in full; `retry_after_s` bigint; ≥ 100 years or past a date's range → pause until 9999-12-31
  (shown as "bez roka"); active pauses are read by `pause_until > now()` however old the row is.

### Third review (owner, 2026-12-18)
- 503 with Retry-After: the whole answering host (the redirect target, if any) is paused at least as long as the
  site asked (`pause_for` = max(own rule, Retry-After)); an unreadable robots.txt honours it too; a 429 on robots.txt
  is a wait, not "no rules". Within one search a host that answered 429, or 503 + Retry-After, is not asked again.
- Shared cache: the gate of the asking product is checked before the cache, on a cached result's final address and
  every redirect on its way (webget records the chain); a refused product never gets or counts another's result.
- `brand_store.record()` returns `saved` true/false; a rolled-back save reports 0 rows and the error (production adds
  it to the image-research problems, the photo test shows it). One automatic retry for transient DB errors; every
  check carries the search's `run_id` (027), so saving the same search twice writes nothing twice.
- 027 changes only known earlier forms (unique (brand_id,url) or (brand_id,url,product_norm,variant_key)); an unknown
  unique rule, unique index or column type stops it before any change, with the reason (tested through `migrate()`).
- `photo_checks.safe_url` drops user/password and masks secret path segments; `scrub_text` masks bare tokens; the
  photo test report is scrubbed in values and keys before it is stored or shown.
- A GTIN-only and an MPN-only record of the same page/name/variant stay separate rows (only a shared identifier, or
  none on either side, joins a row); such a page is offered without the "earlier success" bonus.

### Fourth review (owner, 2026-12-19)
- No environment I can reach has 027 recorded (local demo/test: 026 only); production unknown. 027 was never released,
  so it is still the place for the new table: `brand_library_runs` (run_id primary key) makes a re-save atomic.
- `record()`: saved true / false / None (unknown after a lost answer, never "nothing written"); parallel saves of one
  search write once; a search with no check is claimed too.
- A photo answering 429, or 503 + Retry-After (also after a redirect), pauses the answering domain for the asked time.
- Active pauses: the longest running pause of a key wins; only a later success or "Probaj ponovo" ends one early, never
  a Retry-After, robots.txt or 429 pause.
- Fifth review: the photo test keeps `saved` true/false/None and `save_state` (sacuvano / nije_sacuvano / nepoznato),
  shown as three different messages; a save holds exactly one pool connection (the "already saved" read uses the open
  transaction; the media-host read happens before it).
