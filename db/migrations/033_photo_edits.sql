-- Owner 2026-12-29 (Nina V12): editorial processing of real product photos through OpenAI Image Edits.
--
-- ADDITIVE ONLY: one new table and one new nullable price column; no existing row, trigger or constraint changes.
-- One row per photo Nina wants to process (or processed): the original, its source and identity, Nina's prompt, the
-- model and settings, the result of her comparison of original and processed photo, the rights, the estimate and the
-- real cost. A photo (its content hash) of a product is processed at most ONCE for the text (and once for a cover) (the unique index below): a failed
-- processing is never repeated automatically, a successful one is reused for the same product in any text.
--
-- Rollback of the application: install the previous release (v2026.12.29-64); its code never reads this table or the
-- new column. db/rollback/033_photo_edits_down.sql removes both (only with the owner's OK and a backup).

create table if not exists photo_edits (
  id uuid primary key default gen_random_uuid(),
  article_id uuid not null references articles(id) on delete cascade,
  product text not null default '',                 -- "Brand Name" as in the text
  target text not null default 'u_tekstu' check (target in ('u_tekstu', 'naslovna')),
  placement text not null default '',               -- the section of the text
  replaces_asset_id uuid,                           -- Nina's catalogue photo standing there now (replaced when done)
  sort int not null default 0,
  source_hash text not null,                        -- sha256 of the original photo
  original_path text not null,                      -- the original, as downloaded (storage)
  image_url text not null default '',
  page_url text not null default '',
  publisher text not null default '',
  identity text not null default '',                -- how the product was confirmed (Nina's pick, her link, the library)
  rights jsonb not null default '{}'::jsonb,        -- the source's recorded rights when it was queued
  family text not null default '',                  -- parfem / beauty / fashion / lifestyle
  scene text not null default '',                   -- Nina's own idea for this product
  prompt text not null default '',
  model text not null default '',
  quality text not null default '',
  size text not null default '',
  state text not null default 'ceka' check (state in ('ceka', 'u_obradi', 'obradjeno', 'neuspelo', 'odbaceno')),
  qc jsonb not null default '{}'::jsonb,            -- Nina's comparison (checks, why)
  result_path text,                                 -- the processed editorial photo
  result_asset_id uuid,                             -- the photo in the text made from it
  est_eur numeric(10,4) not null default 0,
  cost_eur numeric(10,4),
  usage jsonb not null default '{}'::jsonb,         -- text / image input / image output tokens as OpenAI reported them
  requested_by uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  done_at timestamptz
);
create index if not exists photo_edits_article on photo_edits(article_id, state);
create index if not exists photo_edits_product on photo_edits(lower(product), state);
-- at most one paid processing of one photo for one product and use (states that were paid or are being paid)
create unique index if not exists photo_edits_once on photo_edits(source_hash, lower(product), target)
  where state in ('u_obradi', 'obradjeno', 'neuspelo');

-- GPT Image prices per 1M tokens, separately for image input (official model page, 2026-12-28: gpt-image-2.6-sunburst
-- $5 text input, $8 image input, $30 image output). The owner can change them in Budžet → Cene modela.
alter table model_prices add column if not exists image_input_per_m_usd numeric(12,4);
update model_prices set image_input_per_m_usd = 8
 where provider = 'openai' and model like 'gpt-image-2.6-sunburst%' and image_input_per_m_usd is null;
