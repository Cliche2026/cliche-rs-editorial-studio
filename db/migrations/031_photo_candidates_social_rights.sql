-- Owner 2026-12-25: Nina shows the relevant photos she found but could not use herself (identity or rights not certain)
-- instead of throwing them away; a photo's permission for a social network is recorded per photo and network; the
-- social posts of a published article (or of an older post on cliche.rs) can be refreshed without touching the article.

create table if not exists photo_candidates (
  id uuid primary key default gen_random_uuid(),
  article_id uuid not null references articles(id) on delete cascade,
  product text not null default '',               -- the product or subject the photo was offered for
  placement text not null default '',             -- where it would stand in the text ("" = spread evenly)
  proposed_use text not null default 'u_tekstu' check (proposed_use in ('naslovna', 'u_tekstu')),
  image_url text not null,                        -- secrets masked; then downloadable = false
  page_url text not null default '',
  publisher text not null default '',
  credit text not null default '',
  license text not null default '',
  stock text,                                     -- pixabay | pexels
  preview_path text,                              -- small picture for the owner's decision only, never published
  full_path text,                                 -- the photo itself, kept only when its address could not be stored
  width int, height int,
  identity text not null default 'neprovereno' check (identity in ('tacan', 'slican', 'nesigurno', 'neprovereno')),
  rights_state text not null default 'nije_utvrdjeno' check (rights_state in ('potvrdjeno', 'nije_utvrdjeno', 'zabranjeno')),
  rights_note text not null default '',
  reason text not null default '',                -- why it is not used already
  downloadable boolean not null default true,
  status text not null default 'predlog' check (status in ('predlog', 'iskorisceno', 'odbaceno')),
  run_id uuid references agent_runs(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (article_id, image_url)
);
create index if not exists photo_candidates_article on photo_candidates(article_id, status);

-- A permission the owner recorded for ONE photo (its exact file) on ONE network. The portal keeps its own confirmation
-- at approval. Never written by an agent. A withdrawn permission stays as history.
create table if not exists photo_permissions (
  id uuid primary key default gen_random_uuid(),
  content_hash text not null,
  platform text not null check (platform in ('instagram', 'facebook', 'tiktok')),
  edit_allowed boolean not null default false,    -- crop, title and logo over the photo
  canva_allowed boolean not null default false,   -- may be sent to Canva (an outside service)
  evidence text not null check (length(btrim(evidence)) >= 5),
  valid_until date,
  article_id uuid references articles(id) on delete set null,
  confirmed_by uuid not null references app_users(id),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
create unique index if not exists photo_permissions_one on photo_permissions(content_hash, platform) where revoked_at is null;

-- One refresh of the social posts of something already published. Exactly one may be open per article or archive post.
create table if not exists social_refreshes (
  id uuid primary key default gen_random_uuid(),
  article_id uuid references articles(id) on delete cascade,
  wp_post_id bigint,
  title text not null,
  url text not null,
  source jsonb not null default '{}'::jsonb,       -- archive post: the text and photos as read from the site
  status text not null default 'na_cekanju' check (status in ('na_cekanju', 'u_toku', 'gotovo', 'neuspelo')),
  comment text not null default '',
  topicality text not null default '',             -- aktuelno | proveriti | zastarelo, with the reason
  note text not null default '',
  attempts int not null default 0,
  error text not null default '',
  run_id uuid references agent_runs(id),
  requested_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  started_at timestamptz,
  finished_at timestamptz,
  check ((article_id is null) <> (wp_post_id is null))
);
create unique index if not exists social_refreshes_open_article on social_refreshes(article_id)
  where article_id is not null and status in ('na_cekanju', 'u_toku');
create unique index if not exists social_refreshes_open_wp on social_refreshes(wp_post_id)
  where wp_post_id is not null and status in ('na_cekanju', 'u_toku');

alter table social_posts add column if not exists refresh_id uuid references social_refreshes(id) on delete set null;
create index if not exists social_posts_refresh on social_posts(refresh_id) where refresh_id is not null;
