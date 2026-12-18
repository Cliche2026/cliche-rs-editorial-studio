-- PR 35, second review (2026-12-18): bring ANY earlier form of migration 026 to the final structure.
--
-- Why a separate file: the runner skips a migration whose name is already in schema_migrations, so a database where an
-- earlier draft of 026 ran (a local demo, never production: PR 35 is not merged or released) would keep the old
-- tables — CREATE TABLE IF NOT EXISTS never changes an existing table. Every statement here is idempotent and ADDITIVE:
-- it adds missing columns, widens one integer and replaces one uniqueness rule with a stricter-keyed one. No row is
-- deleted. On a fresh database (026 just created everything) it only adds what 026 lacks (id_key, bigint).
-- At the end the structure is verified; if anything is still missing the migration fails and changes nothing.

alter table brands add column if not exists edited_by uuid references app_users(id);
alter table brands add column if not exists edited_role text not null default '';
alter table brand_sources add column if not exists edited_by uuid references app_users(id);
alter table brand_sources add column if not exists edited_role text not null default '';
alter table brand_product_pages add column if not exists variant_key text not null default '';
alter table brand_product_pages add column if not exists volume text not null default '';
-- the reliably comparable identifiers a row was made for (GTIN family, MPN): two different declared identifiers on one
-- page, product and variant are two rows, never one merged row
alter table brand_product_pages add column if not exists id_key text not null default '';
-- a site may ask for a wait longer than 68 years (int seconds would overflow): kept exactly
alter table source_checks alter column retry_after_s type bigint;

do $$
declare c record;
begin
  -- the older uniqueness rules (brand+url, then brand+url+product+variant) become brand+url+product+variant+identifiers
  for c in select conname from pg_constraint where conrelid = 'brand_product_pages'::regclass and contype = 'u'
             and conname <> 'brand_product_pages_identity' loop
    execute format('alter table brand_product_pages drop constraint %I', c.conname);
  end loop;
  if not exists (select 1 from pg_constraint where conname = 'brand_product_pages_identity') then
    alter table brand_product_pages add constraint brand_product_pages_identity
      unique (brand_id, url, product_norm, variant_key, id_key);
  end if;
  -- verification: the final structure, or nothing at all
  if (select count(*) from information_schema.columns where table_schema = 'public' and
        (table_name, column_name) in (('brands', 'edited_by'), ('brands', 'edited_role'), ('brand_sources', 'edited_by'),
                                      ('brand_sources', 'edited_role'), ('brand_product_pages', 'variant_key'),
                                      ('brand_product_pages', 'volume'), ('brand_product_pages', 'id_key'))) <> 7
     or (select data_type from information_schema.columns where table_name = 'source_checks' and column_name = 'retry_after_s') <> 'bigint'
     or (select count(*) from pg_constraint where conrelid = 'brand_product_pages'::regclass and contype = 'u') <> 1 then
    raise exception 'Biblioteka brendova: struktura nije ispravna posle nadogradnje (027); ništa nije promenjeno.';
  end if;
end $$;

-- active pauses are read by key and end time (a long Retry-After must stay active however old its row is)
create index if not exists source_checks_pause_until on source_checks(pause_key, created_at desc) where pause_until is not null;
