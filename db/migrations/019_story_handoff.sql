-- Owner's decision 2026-12-14: an Instagram Story must carry a clickable link to the article ("cliche.rs"), not
-- "Link u bio". Instagram's publishing API cannot add the Link sticker, so the Studio does not post Stories itself:
-- when the article is on the site, the Story frames and the article link are handed to the owner, who posts the Story
-- from the Instagram app and adds the Link sticker. The publication job ends as "handed over" (response.manual),
-- and this table tracks whether the owner has posted it.
create table if not exists story_handoffs (
  id uuid primary key default gen_random_uuid(),
  social_post_id uuid not null references social_posts(id) on delete cascade,
  article_id uuid references articles(id) on delete cascade,
  job_id uuid references publication_jobs(id),
  mode text not null check (mode in ('simulated', 'live')),
  article_url text not null,
  sticker_text text not null default 'cliche.rs',
  frames jsonb not null default '[]'::jsonb,   -- [{asset_id, path}] in order
  created_at timestamptz not null default now(),
  posted_at timestamptz,
  posted_by uuid references app_users(id),
  unique (social_post_id, mode)
);
create index if not exists story_handoffs_open on story_handoffs(created_at) where posted_at is null;
