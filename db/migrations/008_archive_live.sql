-- The archive of existing cliche.rs posts is read from the public WordPress REST API (read-only, no credentials,
-- no cost, nothing published), so it runs live: writer and QC need real internal-link candidates.
update integrations set mode = 'live' where key = 'wp_archive' and mode = 'test';
delete from wp_archive where is_simulated;
