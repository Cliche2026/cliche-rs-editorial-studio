-- Removes ONLY what 032_brand_media added (Instagram library). Deletes the found posts and the record of where the
-- owner allowed a video; saved video files stay in storage/media-library until removed by hand. Run only after the
-- owner's separate OK and a verified backup (bash deploy/studio.sh backup).
begin;
drop table if exists brand_media_searches;
drop table if exists brand_media;
delete from schema_migrations where version = '032_brand_media';
commit;
