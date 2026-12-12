-- Owner's request 2026-12-12: a featured image plus one to three photos in the text (fashion above all), in higher
-- resolution, and photos from a brand's own website / Instagram, always credited and clearly marked for the owner.
--
-- visual_assets gets: where the photo goes in the text (placement = heading of the section it closes, sort),
-- the caption printed under it, where it was taken from (source_url / source_page_url) and third_party
-- (a photo Cliché did not make). New formats: web_inline (photo in the text), web_embed (Instagram post embedded
-- by WordPress, nothing downloaded). New origins: source_image, instagram_embed.

alter table visual_assets
  add column if not exists placement text not null default '',
  add column if not exists sort int not null default 0,
  add column if not exists caption text not null default '',
  add column if not exists source_url text,
  add column if not exists source_page_url text,
  add column if not exists third_party boolean not null default false;

alter table visual_assets drop constraint if exists visual_assets_origin_check;
alter table visual_assets add constraint visual_assets_origin_check check (origin in
  ('template_render', 'ai_generated', 'canva', 'owner_upload', 'licensed', 'placeholder', 'source_image', 'instagram_embed'));

-- higher resolution featured image (same 16:9; Canva exports at this size, the internal renderer scales its layout)
update design_templates set width = 1600, height = 900 where key = 'web_featured' and width = 1200 and height = 675;

-- what the owner approved is what goes out: the source and caption of a photo can't change behind an approval
create or replace function visual_assets_guard() returns trigger language plpgsql as $$
begin
  if tg_op = 'UPDATE' then
    if new.storage_path <> old.storage_path or new.content_hash <> old.content_hash
       or new.format <> old.format or new.article_id is distinct from old.article_id
       or new.placement is distinct from old.placement or new.sort is distinct from old.sort
       or new.caption is distinct from old.caption or new.credit is distinct from old.credit
       or new.source_url is distinct from old.source_url or new.third_party is distinct from old.third_party then
      raise exception 'visual asset content is immutable; create a new asset instead' using errcode = 'P0001';
    end if;
  end if;
  if tg_op = 'DELETE' then
    raise exception 'visual assets are deactivated, not deleted' using errcode = 'P0001';
  end if;
  return new;
end $$;

create or replace function article_publish_hash(p_version uuid) returns text language sql stable as $$
  select sha256_hex(v.content_hash || '|' || coalesce((
      select string_agg(a.content_hash, ',' order by a.content_hash)
        from visual_assets a
       where a.article_id = v.article_id and a.active and a.social_post_id is null
         and a.format in ('web_featured', 'web_inline', 'web_embed')), ''))
    from article_versions v where v.id = p_version
$$;

create or replace function build_publication_payload(j publication_jobs) returns jsonb language sql stable as $$
  select case when j.content_type = 'article' then (
    select jsonb_build_object(
      'kind', 'article', 'article_id', v.article_id, 'version_id', v.id, 'version_no', v.version_no,
      'headline', v.headline, 'subtitle', v.subtitle, 'intro', v.intro, 'body_md', v.body_md,
      'tags', to_jsonb(v.tags), 'seo_title', v.seo_title, 'meta_description', v.meta_description,
      'slug', v.slug, 'sources', v.sources,
      'category', (select jsonb_build_object('slug', c.slug, 'wp_category_id', c.wp_category_id)
                     from categories c where c.id = v.category_id),
      'assets', coalesce((select jsonb_agg(jsonb_build_object('id', a.id, 'path', a.storage_path, 'format', a.format,
                              'alt', a.alt_text, 'credit', a.credit, 'hash', a.content_hash, 'primary', a.is_primary,
                              'mime', a.mime, 'origin', a.origin, 'caption', a.caption, 'placement', a.placement,
                              'sort', a.sort, 'source_url', a.source_url, 'source_page_url', a.source_page_url,
                              'third_party', a.third_party) order by a.is_primary desc, a.sort, a.created_at)
                            from visual_assets a where a.article_id = v.article_id and a.active
                             and a.social_post_id is null and a.format in ('web_featured', 'web_inline', 'web_embed')), '[]'::jsonb),
      'idempotency_key', j.idempotency_key)
    from article_versions v where v.id = j.article_version_id)
  else (
    select jsonb_build_object(
      'kind', 'social_post', 'social_post_id', s.id, 'channel', s.channel, 'version_no', s.version_no,
      'caption', s.caption, 'hashtags', to_jsonb(s.hashtags), 'slides', s.slides,
      'link_url', coalesce((select p.external_url from publications p
                             where s.link_url is not null and p.content_type = 'article' and p.channel = 'website'
                               and p.content_key = s.article_id::text and p.mode = j.mode and p.external_url is not null
                             order by p.published_at desc limit 1), s.link_url),
      'assets', coalesce((select jsonb_agg(jsonb_build_object('id', a.id, 'path', a.storage_path, 'format', a.format,
                              'alt', a.alt_text, 'hash', a.content_hash) order by u.ord)
                            from unnest(s.asset_ids) with ordinality u(aid, ord) join visual_assets a on a.id = u.aid), '[]'::jsonb),
      'idempotency_key', j.idempotency_key)
    from social_posts s where s.id = j.social_post_id)
  end
$$;

-- Owner's review of PR 10 (2026-12-12): Pexels as a free source (origin stock_photo), AI photos in the text at low
-- quality and the featured image at medium, with a price per quality for the Budget.
alter table visual_assets drop constraint if exists visual_assets_origin_check;
alter table visual_assets add constraint visual_assets_origin_check check (origin in
  ('template_render', 'ai_generated', 'canva', 'owner_upload', 'licensed', 'placeholder', 'source_image', 'instagram_embed',
   'stock_photo'));

-- per-image ESTIMATES for the reservation (1536 px sizes, ~1.5x the 1024x1024 figures); the cost actually recorded comes
-- from the tokens OpenAI reports, at the gpt-image-2 token prices. Not verified on openai.com: owner may correct them.
insert into model_prices(provider, model, kind, input_per_m_usd, cached_input_per_m_usd, output_per_m_usd, per_image_usd, tier, verified_at, source_url)
values ('openai', 'gpt-image-2:low', 'image', 5, 1.25, 30, 0.0100, 'cheap', null, 'https://wavespeed.ai/blog/posts/gpt-image-2-pricing-2026/ (procena)'),
       ('openai', 'gpt-image-2:medium', 'image', 5, 1.25, 30, 0.0800, 'mid', null, 'https://wavespeed.ai/blog/posts/gpt-image-2-pricing-2026/ (procena)'),
       ('openai', 'gpt-image-2:high', 'image', 5, 1.25, 30, 0.3200, 'strong', null, 'https://wavespeed.ai/blog/posts/gpt-image-2-pricing-2026/ (procena)')
on conflict (provider, model) do nothing;

-- the Designer now makes two calls per text (plan, then choosing among photo previews)
update agents set daily_task_limit = 24 where key = 'designer' and daily_task_limit = 12;
