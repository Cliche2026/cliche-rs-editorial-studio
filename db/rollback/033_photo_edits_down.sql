-- Removes ONLY what 033_photo_edits added. Processed photos already placed in texts stay (visual_assets); their
-- processing record (prompt, QC, cost) is lost. Files in storage stay until removed by hand. Run only after the
-- owner's separate OK and a verified backup (bash deploy/studio.sh backup).
begin;
drop table if exists photo_edits;
alter table model_prices drop column if exists image_input_per_m_usd;
delete from schema_migrations where version = '033_photo_edits';
commit;
