-- Rollback of migration 026 (PR 35, Cliché Brand & Media Library). Run ONLY when going back to a release before PR 35
-- AND the library should be removed too; the previous code (v2026.12.18-2) never reads these tables, so leaving them in
-- place is also safe. Removes only what 026 added: no existing table, column or row is touched.
--
--   docker compose exec -T db psql -U studio studio < db/rollback/026_brand_library_down.sql
begin;
drop table if exists source_checks;
drop table if exists brand_product_pages;
drop table if exists brand_sources;
drop trigger if exists brands_unique_names on brands;
drop table if exists brands;
drop function if exists brands_unique_names();
delete from schema_migrations where version = '026_brand_library';
commit;
