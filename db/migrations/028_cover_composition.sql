-- Owner 2026-12-21: Nina's featured photo for a product text may be a composition of 2–5 original product photos.
-- One nullable column on visual_assets keeps, for such a cover, every part with its source, the rights recorded for
-- that source and what was done to it (services/cover.describe). NULL for every other asset; no existing row changes.
-- Like the source and credit, it can't change behind an approval: the guard below now covers it too.

alter table visual_assets add column if not exists composition jsonb;

create or replace function visual_assets_guard() returns trigger language plpgsql as $$
begin
  if tg_op = 'UPDATE' then
    if new.storage_path <> old.storage_path or new.content_hash <> old.content_hash
       or new.format <> old.format or new.article_id is distinct from old.article_id
       or new.placement is distinct from old.placement or new.sort is distinct from old.sort
       or new.caption is distinct from old.caption or new.credit is distinct from old.credit
       or new.source_url is distinct from old.source_url or new.third_party is distinct from old.third_party
       or new.composition is distinct from old.composition then
      raise exception 'visual asset content is immutable; create a new asset instead' using errcode = 'P0001';
    end if;
  end if;
  if tg_op = 'DELETE' then
    raise exception 'visual assets are deactivated, not deleted' using errcode = 'P0001';
  end if;
  return new;
end $$;
