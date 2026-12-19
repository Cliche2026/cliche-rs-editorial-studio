-- DESTRUCTIVE: deletes the Cliché brand library (migrations 026 and 027, PR 35) with everything the owner confirmed in it.
--
-- NOT part of a normal rollback. To go back to the release before PR 35, just install v2026.12.18-2: its code never
-- reads these tables and the library's data stays for later. Run this script ONLY after the owner's separate written OK
-- AND a verified backup of the database (`studio.sh backup`, then check the file exists). It refuses to run unless the
-- confirmation setting below is given:
--
--   docker compose exec -T -e PGOPTIONS='-c cliche.potvrda_brisanja=BRISEM_BIBLIOTEKU' db psql -U studio studio \
--     < db/rollback/026_brand_library_down.sql
--
-- Removes only what 026 added: no other table, column or row is touched.
begin;
do $$
begin
  if coalesce(current_setting('cliche.potvrda_brisanja', true), '') <> 'BRISEM_BIBLIOTEKU' then
    raise exception 'Biblioteka nije obrisana: nedostaje potvrda (cliche.potvrda_brisanja). Prvo odobrenje vlasnice i rezervna kopija.';
  end if;
end $$;
drop table if exists brand_library_runs;
drop table if exists source_checks;
drop table if exists brand_product_pages;
drop table if exists brand_sources;
drop trigger if exists brands_unique_names on brands;
drop table if exists brands;
drop function if exists brands_unique_names();
delete from schema_migrations where version in ('026_brand_library', '027_brand_library_upgrade');
commit;
