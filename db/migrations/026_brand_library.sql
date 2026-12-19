-- PR 35 (owner 2026-12-18): Cliché Brand & Media Library — Nina's lasting memory of brands and photo sources.
--
-- ADDITIVE ONLY: four new tables, no existing table, column, row, trigger or constraint is changed (visual_assets and
-- its approval guard stay exactly as they are). Nothing is filled here: the first fill of the library from existing
-- Studio data is a separate step the owner starts herself (Vizuali → Brendovi → Početno punjenje, or
-- `python -m app.brand_backfill`), first as a preview.
--
-- Rollback of the application: install the previous release (v2026.12.18-2). Its code never reads these tables, so it
-- runs with them in place and the library's data is KEPT. db/rollback/026_brand_library_down.sql deletes the library;
-- it refuses to run without an explicit confirmation and is only for after the owner's separate OK and a verified backup.
--
-- Separate dimensions of a source (owner, point 4 and 8), never derived from one another:
--   trust_status   — is it really the brand's own source?  otkriven / verovatan / potvrdjen / odbijen
--   availability   — can it be read now?                   from the pauses in source_checks (never permanent)
--   success        — has it given photos?                  success_count, fail_count, last_success_at, max size
--   rights_status  — may Cliché use material from it?      nepoznato by default; only the owner confirms

create table if not exists brands (
  id uuid primary key default gen_random_uuid(),
  name text not null,                               -- as shown: "Lancôme", "L'Oréal Paris"
  norm_name text not null unique,                   -- compact key: lowercase ASCII without spaces or signs ("lancome")
  aliases text[] not null default '{}',             -- other spellings ("Lancome", "LANCÔME")
  alias_norms text[] not null default '{}',         -- their compact keys (kept by the code, checked by the trigger)
  category_ids uuid[] not null default '{}',
  parent_company text,                              -- only from a reliable source or the owner (never guessed)
  parent_company_note text not null default '',     -- where that came from
  owner_notes text not null default '',
  status text not null default 'aktivan' check (status in ('aktivan', 'spojen')),
  merged_into uuid references brands(id),           -- a wrongly duplicated profile merged by the owner (kept, not deleted)
  created_from text not null default 'nina',        -- nina, pocetno_punjenje, vlasnica
  owner_edited boolean not null default false,      -- edited by a person (owner or staff): a re-fill never overwrites
  edited_by uuid references app_users(id),          -- who edited it last, and in which role (owner / admin / editor):
  edited_role text not null default '',             -- a staff edit is never shown as the owner's
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check ((status = 'spojen') = (merged_into is not null))
);
create index if not exists brands_alias_norms on brands using gin(alias_norms);

-- no two brands may answer to the same name: "Lancôme" and "Lancome" are one brand; L'Oréal Paris, Lancôme, Vichy and
-- La Roche-Posay stay separate profiles (a shared parent company never merges brands)
create or replace function brands_unique_names() returns trigger language plpgsql as $$
begin
  perform pg_advisory_xact_lock(hashtext('brands_unique_names'));
  if new.status = 'aktivan' and exists (
      select 1 from brands b
       where b.id <> new.id and b.status = 'aktivan'
         and (b.norm_name = any(new.alias_norms) or new.norm_name = any(b.alias_norms) or b.alias_norms && new.alias_norms)) then
    raise exception 'brand name or alias already belongs to another brand' using errcode = 'P0001';
  end if;
  new.updated_at := now();
  return new;
end $$;
drop trigger if exists brands_unique_names on brands;
create trigger brands_unique_names before insert or update on brands for each row execute function brands_unique_names();


create table if not exists brand_sources (
  id uuid primary key default gen_random_uuid(),
  brand_id uuid not null references brands(id) on delete cascade,
  host text not null,                               -- www-less host: "lancome.fr", "press.bmwgroup.com"
  path_prefix text not null default '',             -- '' = the whole site; '/press' = a section of it (press centre)
  url text not null,                                -- the base address shown to the owner (scheme://host[/prefix])
  kind text not null default 'zvanicni' check (kind in
    ('zvanicni', 'regionalni', 'medjunarodni', 'press', 'media_biblioteka', 'prodavac', 'distributer', 'nepoznat')),
  country text not null default '',                 -- ISO code when the address says it (rs, fr, us...)
  trust_status text not null default 'otkriven' check (trust_status in ('otkriven', 'verovatan', 'potvrdjen', 'odbijen')),
  trust_method text not null default '',            -- '' (not confirmed), vlasnica, izbor_zemalja (hreflang of a confirmed site)
  trust_evidence jsonb not null default '{}'::jsonb,
  trust_by uuid references app_users(id),
  trust_at timestamptz,
  approved_seller boolean not null default false,   -- an approved shop / distributor: only the owner sets it
  discovered_from text[] not null default '{}',     -- milicina_pretraga, link_proizvoda, uklonjen_link, izvor_teksta, link_teksta, vizual, nina, vlasnica
  first_article_id uuid,                            -- no foreign key: the library outlives a content reset
  seen_articles uuid[] not null default '{}',       -- texts that led to it (a re-fill adds nothing twice)
  success_count int not null default 0,             -- production searches with a usable relevant photo from it
  fail_count int not null default 0,                -- production searches where it gave nothing (refusal, error, no photo)
  relevant_total int not null default 0,
  max_width int, max_height int,
  last_checked_at timestamptz,
  last_success_at timestamptz,
  rights_status text not null default 'nepoznato' check (rights_status in ('nepoznato', 'u_proveri', 'potvrdjeno', 'odbijeno')),
  -- the terms of THIS source as the owner recorded them; they never cover every photo of the brand or domain by
  -- themselves (PR 36 records rights per photo). Keys: license_type, evidence_url, evidence_note, credit_required,
  -- valid_until, scope, edit_restrictions, platforms[] (portal, instagram, facebook, tiktok, video),
  -- uses[] (urednicka, organska, placena)
  rights jsonb not null default '{}'::jsonb,
  rights_by uuid references app_users(id),
  rights_at timestamptz,
  owner_notes text not null default '',
  owner_edited boolean not null default false,      -- edited by a person: Nina and a re-fill never change trust or kind
  edited_by uuid references app_users(id),
  edited_role text not null default '',             -- owner / admin / editor: who really made the last manual change
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (brand_id, host, path_prefix)
);
create index if not exists brand_sources_host on brand_sources(host);
create index if not exists brand_sources_pending on brand_sources(trust_status) where trust_status in ('otkriven', 'verovatan');


-- Owner, point 5: a product page that worked is remembered, so the next text about the same product starts there.
-- Needed as its own table because one brand has many products and one product many pages (per variant, per country);
-- the counters of a whole domain (brand_sources) can't say WHICH page gave the photo. No photo file is stored here.
create table if not exists brand_product_pages (
  id uuid primary key default gen_random_uuid(),
  brand_id uuid not null references brands(id) on delete cascade,
  brand_source_id uuid references brand_sources(id) on delete set null,
  url text not null,                                -- secrets masked, tracking parameters removed
  host text not null,
  product_name text not null default '',
  product_norm text not null default '',            -- compact key of brand + name, for finding it again
  variant text not null default '',                 -- as written: shade, colour, size, volume
  variant_key text not null default '',             -- compact key of the variant ("02nude|30ml"): S25 is not S25+, 30 ml is not 50 ml
  volume text not null default '',                  -- the volume(s) in one comparable form ("30ml")
  identifiers jsonb not null default '{}'::jsonb,   -- what Milica gave (sku, ean, gtin, mpn)
  found_via text not null default '',               -- Miličin link, Miličino istraživanje, mapa sajta, link sa stranice...
  status text not null default 'kandidat' check (status in ('kandidat', 'uspesna', 'bez_rezultata')),
  success_count int not null default 0,
  fail_count int not null default 0,
  relevant_last int not null default 0,
  max_width int, max_height int,
  first_article_id uuid,
  last_checked_at timestamptz,
  last_success_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  -- one category or model page may hold several products and variants: one row for each, never mixed (review 18.12.)
  unique (brand_id, url, product_norm, variant_key)
);
create index if not exists brand_product_pages_norm on brand_product_pages(product_norm);


-- Every check of a source (owner, point 6), production and photo-test rows kept apart by mode: a test never pauses or
-- changes anything production uses. A pause belongs to the level it was earned at — one photo, one page, one section
-- of a site, or the whole domain — and always ends (pause_until). The newest row of a pause_key decides; a later
-- success or the owner's "Probaj ponovo" (outcome rucno) ends it.
create table if not exists source_checks (
  id uuid primary key default gen_random_uuid(),
  mode text not null default 'produkcija' check (mode in ('produkcija', 'test')),
  brand_id uuid references brands(id) on delete cascade,
  brand_source_id uuid references brand_sources(id) on delete set null,
  product_page_id uuid references brand_product_pages(id) on delete set null,
  article_id uuid,                                  -- no foreign key: the history outlives a content reset
  url text not null default '',
  host text not null default '',
  level text not null check (level in ('fotografija', 'stranica', 'sekcija', 'domen', 'robots', 'mapa')),
  outcome text not null check (outcome in ('uspeh', 'bez_rezultata', 'nije_pronadjeno', 'odbijeno', 'zastita', 'robots',
                                           'previse_zahteva', 'greska_servera', 'mreza', 'ogranicenje', 'rucno')),
  http_status int,
  retry_after_s int,
  relevant int not null default 0,
  usable int not null default 0,
  max_width int, max_height int,
  note text not null default '',
  pause_level text check (pause_level in ('fotografija', 'stranica', 'sekcija', 'domen')),
  pause_key text,                                   -- photo/page url, host + section, or host
  pause_until timestamptz,
  created_by uuid references app_users(id),
  created_at timestamptz not null default now()
);
create index if not exists source_checks_pause on source_checks(mode, pause_key, created_at desc) where pause_key is not null;
create index if not exists source_checks_source on source_checks(brand_source_id, created_at desc);
create index if not exists source_checks_brand on source_checks(brand_id, created_at desc);
