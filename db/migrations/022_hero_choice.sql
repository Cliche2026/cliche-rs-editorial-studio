-- Owner's request 2026-12-15: on the approval page the owner ticks whether the article goes FIRST in the hero at the
-- top of the cliche.rs homepage. That hero shows the newest sticky posts (checked on the site: its five articles are
-- exactly the five newest sticky posts), so a ticked article is published as a sticky post and, being the newest,
-- comes first. The choice is part of the approval (what the owner approved is what goes out), so it lives on the
-- approval row and cannot change afterwards; the publication payload carries it to the WordPress adapter.

alter table approvals add column if not exists hero boolean not null default false;

create or replace function approvals_hero_guard() returns trigger language plpgsql as $$
begin
  if new.hero is distinct from old.hero then
    raise exception 'approvals are immutable' using errcode = 'P0001';
  end if;
  return new;
end $$;
drop trigger if exists approvals_hero_guard on approvals;
create trigger approvals_hero_guard before update on approvals for each row execute function approvals_hero_guard();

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
      'hero', coalesce((select ap.hero from approvals ap where ap.id = j.approval_id), false),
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
