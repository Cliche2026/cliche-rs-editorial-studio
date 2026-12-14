-- Owner request 2026-12-14: the Instagram bio link is a Lnk.Bio page. Every article that goes live on cliche.rs
-- is added to the top of that page (Lnk.Bio API, Private App). One row per article and mode; the row is written
-- before the call so a repeated run never adds the same link twice.
create table if not exists bio_links (
  id uuid primary key default gen_random_uuid(),
  article_id uuid not null references articles(id) on delete cascade,
  mode text not null check (mode in ('live', 'simulated')),
  state text not null default 'pending' check (state in ('pending', 'added', 'failed', 'removed')),
  title text not null,
  url text not null,
  image_url text,
  external_id text,
  error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (article_id, mode)
);
create index if not exists bio_links_added on bio_links (mode, created_at desc) where state = 'added';
