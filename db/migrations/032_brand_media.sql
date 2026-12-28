-- Owner 2026-12-28 (Nina V10): Instagram posts and Reels of the products, found on the brands' OFFICIAL accounts.
--
-- ADDITIVE ONLY: two new tables; no existing table, row, trigger or constraint changes.
-- Found through the official Instagram Graph API (Business Discovery, the Studio's own connected professional
-- account): only what that API returns; no scraping, no login, no bypassing of Instagram's limits. A reel whose owner
-- turned downloads off, or a video with licensed music, comes without a file address: it stays a link.
--
-- rights_status is 'nepoznato' for everything found; only the owner changes it. A video file is saved to the
-- Studio's storage only after she marked that one item 'dozvoljeno'.
--
-- Rollback of the application: install the previous release (v2026.12.28-61); its code never reads these tables or
-- columns, so they can stay in place.

create table if not exists brand_media (
  id uuid primary key default gen_random_uuid(),
  brand_id uuid,                                    -- brands.id; no foreign key, so the brand library rollback (026) stays possible
  brand_name text not null default '',
  product text not null default '',                 -- the product of the text it was found for ("Brand Name")
  product_norm text not null default '',
  platform text not null default 'instagram' check (platform in ('instagram')),
  media_kind text not null check (media_kind in ('objava', 'reel', 'video', 'karusel')),
  external_id text not null default '',
  permalink text not null unique,                   -- one row per post: never found or stored twice
  account text not null default '',                 -- the account's username
  official boolean not null default false,          -- the account's own website is the brand's official site
  caption text not null default '',
  posted_at timestamptz,
  file_available boolean not null default false,    -- Instagram returned a file address (it may refuse for a reel)
  match_level text not null default 'nesigurno' check (match_level in ('tacan', 'model', 'nesigurno')),
  match_reason text not null default '',
  rights_status text not null default 'nepoznato' check (rights_status in ('nepoznato', 'u_proveri', 'dozvoljeno', 'odbijeno')),
  rights_note text not null default '',
  rights_by uuid references app_users(id),
  rights_at timestamptz,
  storage_path text,                                -- the saved video (only when allowed)
  saved_at timestamptz,
  save_error text not null default '',
  article_ids uuid[] not null default '{}',         -- texts it was found for (no foreign key: the library outlives a reset)
  found_via text not null default 'instagram_business_discovery',
  found_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (rights_status = 'dozvoljeno' or storage_path is null)
);
create index if not exists brand_media_product on brand_media(product_norm);
create index if not exists brand_media_articles on brand_media using gin(article_ids);

-- One search of one account: the next text about the same brand does not search again before refresh_days (a
-- failed search, such as an expired token, pauses only one day). An
-- official account found once is the brand's handle from then on.
create table if not exists brand_media_searches (
  account text primary key,
  brand_id uuid,                                    -- brands.id; no foreign key, so the brand library rollback (026) stays possible
  searched_at timestamptz not null default now(),
  ok boolean not null default false,
  official boolean not null default false,
  result text not null default '',
  found int not null default 0,
  media jsonb not null default '[]'::jsonb          -- what the official account showed then (no file addresses: they expire),
                                                    -- so a later text about another product of the brand is matched without a new call
);
