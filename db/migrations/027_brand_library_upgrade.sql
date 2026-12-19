-- PR 35, second and third review (2026-12-18): bring a KNOWN earlier form of migration 026 to the final structure.
--
-- Why a separate file: the runner skips a migration whose name is already in schema_migrations, so a database where an
-- earlier draft of 026 ran (a local demo, never production: PR 35 is not merged or released) would keep the old
-- tables — CREATE TABLE IF NOT EXISTS never changes an existing table.
--
-- Known earlier forms of brand_product_pages (the only ones this file changes):
--   A) first draft 713a8c4:   unique (brand_id, url)
--   B) first review 3ddb2b2:  unique (brand_id, url, product_norm, variant_key)
--   C) final (026 today):     unique (brand_id, url, product_norm, variant_key)  -> + id_key
-- Third review, point 4: ANY other uniqueness rule, unique index or a column of an unexpected type stops the migration
-- BEFORE anything is changed, with the reason; the runner's transaction rolls back and 027 is not recorded, so no row,
-- column or rule is lost and the migration can run again after the owner decides. No row is ever deleted.

do $$
declare
  r record;
  cols text;
  bad text := '';
begin
  -- 1. pre-flight: every unique constraint must be one of the known ones
  for r in select c.conname,
                  (select string_agg(a.attname, ',' order by k.ord) from unnest(c.conkey) with ordinality k(n, ord)
                     join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.n) as cols
             from pg_constraint c where c.conrelid = 'brand_product_pages'::regclass and c.contype = 'u' loop
    if r.cols not in ('brand_id,url', 'brand_id,url,product_norm,variant_key', 'brand_id,url,product_norm,variant_key,id_key') then
      bad := bad || format(' nepoznato ograničenje %s (%s);', r.conname, r.cols);
    end if;
  end loop;
  -- 2. no unique index that is not one of those constraints (a hand-made one could reject rows the code writes)
  for r in select i.indexrelid::regclass::text as idx from pg_index i
            where i.indrelid = 'brand_product_pages'::regclass and i.indisunique and not i.indisprimary
              and not exists (select 1 from pg_constraint c where c.conindid = i.indexrelid) loop
    bad := bad || format(' nepoznat jedinstveni indeks %s;', r.idx);
  end loop;
  -- 3. columns that already exist must have the expected type
  for r in select table_name, column_name, data_type from information_schema.columns
            where table_schema = 'public' and (table_name, column_name) in
              (('brands', 'edited_by'), ('brands', 'edited_role'), ('brand_sources', 'edited_by'), ('brand_sources', 'edited_role'),
               ('brand_product_pages', 'variant_key'), ('brand_product_pages', 'volume'), ('brand_product_pages', 'id_key'),
               ('source_checks', 'retry_after_s'), ('source_checks', 'run_id')) loop
    if (r.column_name in ('edited_by', 'run_id') and r.data_type <> 'uuid')
       or (r.column_name in ('edited_role', 'variant_key', 'volume', 'id_key') and r.data_type <> 'text')
       or (r.column_name = 'retry_after_s' and r.data_type not in ('integer', 'bigint')) then
      bad := bad || format(' kolona %s.%s ima neočekivan tip %s;', r.table_name, r.column_name, r.data_type);
    end if;
  end loop;
  if bad <> '' then
    raise exception 'Biblioteka brendova (027): neočekivana struktura, ništa nije promenjeno:%', bad
      using hint = 'Migracija je zaustavljena pre izmena; podaci su netaknuti. Potrebna je odluka vlasnice.';
  end if;
end $$;

-- 4. additive changes only
alter table brands add column if not exists edited_by uuid references app_users(id);
alter table brands add column if not exists edited_role text not null default '';
alter table brand_sources add column if not exists edited_by uuid references app_users(id);
alter table brand_sources add column if not exists edited_role text not null default '';
alter table brand_product_pages add column if not exists variant_key text not null default '';
alter table brand_product_pages add column if not exists volume text not null default '';
-- the reliably comparable identifiers a row was made for (GTIN family, MPN): different declared identities on one
-- page, product and variant are separate rows, never one merged row
alter table brand_product_pages add column if not exists id_key text not null default '';
-- a site may ask for a wait longer than 68 years (int seconds would overflow): kept exactly
alter table source_checks alter column retry_after_s type bigint;
-- the search that wrote a check (third review, point 3): a repeated save of one search never writes it twice
alter table source_checks add column if not exists run_id uuid;
create index if not exists source_checks_run on source_checks(run_id) where run_id is not null;
-- one row per saved search (fourth review, point 2): the primary key makes a second save of the same search wait for
-- the first and then write nothing — atomic, also for a search that wrote no check
create table if not exists brand_library_runs (
  run_id uuid primary key,
  mode text not null check (mode in ('produkcija', 'test')),
  article_id uuid,
  checks int not null default 0,
  pages int not null default 0,
  sources int not null default 0,
  saved_at timestamptz not null default now()
);
-- active pauses are read by key and end time (a long Retry-After must stay active however old its row is)
create index if not exists source_checks_pause_until on source_checks(pause_key, created_at desc) where pause_until is not null;

do $$
declare r record;
begin
  -- 5. the KNOWN earlier rules (A, B) become the final one; nothing else was found in step 1
  for r in select c.conname,
                  (select string_agg(a.attname, ',' order by k.ord) from unnest(c.conkey) with ordinality k(n, ord)
                     join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.n) as cols
             from pg_constraint c where c.conrelid = 'brand_product_pages'::regclass and c.contype = 'u' loop
    if r.cols in ('brand_id,url', 'brand_id,url,product_norm,variant_key') then
      execute format('alter table brand_product_pages drop constraint %I', r.conname);
    end if;
  end loop;
  if not exists (select 1 from pg_constraint where conrelid = 'brand_product_pages'::regclass and contype = 'u'
                   and conname = 'brand_product_pages_identity') then
    alter table brand_product_pages add constraint brand_product_pages_identity
      unique (brand_id, url, product_norm, variant_key, id_key);
  end if;
  -- 6. verification: the final structure, or nothing at all (the runner rolls the whole file back)
  if (select count(*) from information_schema.columns where table_schema = 'public' and
        (table_name, column_name) in (('brands', 'edited_by'), ('brands', 'edited_role'), ('brand_sources', 'edited_by'),
                                      ('brand_sources', 'edited_role'), ('brand_product_pages', 'variant_key'),
                                      ('brand_product_pages', 'volume'), ('brand_product_pages', 'id_key'),
                                      ('source_checks', 'run_id'))) <> 8
     or (select data_type from information_schema.columns where table_schema = 'public' and table_name = 'source_checks'
           and column_name = 'retry_after_s') <> 'bigint'
     or (select count(*) from pg_constraint where conrelid = 'brand_product_pages'::regclass and contype = 'u') <> 1
     or to_regclass('public.brand_library_runs') is null then
    raise exception 'Biblioteka brendova (027): struktura nije ispravna posle nadogradnje; ništa nije promenjeno.';
  end if;
end $$;
