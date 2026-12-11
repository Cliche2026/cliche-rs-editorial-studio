-- Review 2, finding 7: social posts never go out before their article is on the site, and they carry its current link.
-- * The gate keeps a social job WAITING (pending, not failed) until the article has a website publication in the same
--   mode. If the article itself was rejected or its publishing definitively failed, the social job waits too and says so.
-- * When an article gets a new version with another slug, its unpublished social posts get the new link; this is a
--   content change, so their approvals are invalidated as for any edit (owner approves the new link).
-- * The payload sends the article's real published URL (WordPress may have adjusted the slug).

create or replace function sync_social_links() returns trigger language plpgsql as $$
declare new_slug text;
begin
  if new.current_version_id is distinct from old.current_version_id then
    select slug into new_slug from article_versions where id = new.current_version_id;
    if new_slug is not null and new_slug <> '' then
      update social_posts set link_url = 'https://cliche.rs/' || new_slug || '/'
       where article_id = new.id and link_url is not null
         and link_url is distinct from 'https://cliche.rs/' || new_slug || '/'
         and state not in ('publishing', 'published', 'rejected');
    end if;
  end if;
  return new;
end $$;
drop trigger if exists articles_sync_social_links on articles;
create trigger articles_sync_social_links after update of current_version_id on articles
  for each row execute function sync_social_links();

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
                              'alt', a.alt_text, 'credit', a.credit, 'hash', a.content_hash, 'primary', a.is_primary))
                            from visual_assets a where a.article_id = v.article_id and a.active
                             and a.social_post_id is null and a.format in ('web_featured', 'web_inline')), '[]'::jsonb),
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

-- THE publish gate. Every publishing worker must call this and publish only the returned payload.
create or replace function claim_publication_job(p_job uuid, p_worker text default 'worker') returns jsonb
language plpgsql as $$
declare
  j publication_jobs; a approvals; integ integrations; cur_hash text; paused boolean; paused_channels jsonb;
  fail_reason text; s_article uuid;
begin
  select * into j from publication_jobs where id = p_job for update;
  if not found then return jsonb_build_object('ok', false, 'reason', 'job_not_found'); end if;
  if j.state <> 'pending' then return jsonb_build_object('ok', false, 'reason', 'job_not_pending', 'state', j.state); end if;
  if j.scheduled_for > now() then return jsonb_build_object('ok', false, 'reason', 'not_due', 'scheduled_for', j.scheduled_for); end if;

  select coalesce((value)::boolean, false) into paused from settings where key = 'publishing_paused';
  if coalesce(paused, false) then return jsonb_build_object('ok', false, 'reason', 'publishing_paused'); end if;
  select value into paused_channels from settings where key = 'paused_channels';
  if paused_channels is not null and paused_channels ? j.channel::text then
    return jsonb_build_object('ok', false, 'reason', 'channel_paused');
  end if;

  -- review 2, finding 7: a social post linking to an article goes out only after that article is on the site
  if j.content_type = 'social_post' then
    select article_id into s_article from social_posts where id = j.social_post_id;
    if s_article is not null and not exists (
        select 1 from publications p where p.content_type = 'article' and p.channel = 'website'
           and p.content_key = s_article::text and p.mode = j.mode) then
      update publication_jobs set last_error = 'čeka da članak bude objavljen na sajtu'
       where id = j.id and last_error is distinct from 'čeka da članak bude objavljen na sajtu';
      return jsonb_build_object('ok', false, 'reason', 'waiting_for_article');
    end if;
  end if;

  select * into integ from integrations where key = channel_integration(j.channel);
  if j.mode = 'live' and (integ.key is null or integ.mode <> 'live' or integ.live_authorized_at is null) then
    fail_reason := 'live_mode_not_authorized';
  elsif integ.key is not null and integ.mode = 'disabled' then
    fail_reason := 'integration_disabled';
  end if;

  if fail_reason is null then
    select * into a from approvals where id = j.approval_id;
    if a.id is null or not a.valid or a.decision <> 'approved' or a.channel <> j.channel then
      fail_reason := 'no_valid_approval';
    elsif j.content_type = 'article' then
      if (select current_version_id from articles where id = j.article_id) <> j.article_version_id
         or a.article_version_id <> j.article_version_id then
        fail_reason := 'version_mismatch';
      else
        cur_hash := article_publish_hash(j.article_version_id);
      end if;
    else
      if (select version_no from social_posts where id = j.social_post_id) <> a.social_version_no then
        fail_reason := 'version_mismatch';
      else
        cur_hash := social_post_hash(j.social_post_id);
      end if;
    end if;
    if fail_reason is null and cur_hash is distinct from a.content_hash then
      fail_reason := 'content_hash_mismatch';
    end if;
  end if;

  if fail_reason is null and exists (
      select 1 from publications p where p.channel = j.channel and p.content_key = j.content_key and p.mode = j.mode) then
    fail_reason := 'already_published';
  end if;

  if fail_reason is not null then
    update publication_jobs set state = 'failed', last_error = 'gate: ' || fail_reason where id = j.id;
    insert into audit_logs(actor_kind, actor_id, action, entity, entity_id, details)
    values ('system', p_worker, 'publish.gate_refused', 'publication_job', j.id::text, jsonb_build_object('reason', fail_reason));
    insert into notifications(level, title, body, link)
    values ('error', 'Objava zaustavljena', 'Provera pre objave nije prošla: ' || fail_reason, '/approvals');
    return jsonb_build_object('ok', false, 'reason', fail_reason);
  end if;

  perform set_config('studio.gate_job', j.id::text, true);
  update publication_jobs
     set state = 'claimed', claimed_at = now(), claimed_by = p_worker, attempts = attempts + 1,
         payload = build_publication_payload(j)
   where id = j.id
  returning * into j;
  if j.content_type = 'article' then
    update articles set state = 'publishing' where id = j.article_id and state in ('approved', 'scheduled');
  else
    update social_posts set state = 'publishing' where id = j.social_post_id and state in ('approved', 'scheduled');
  end if;
  insert into audit_logs(actor_kind, actor_id, action, entity, entity_id, details)
  values ('system', p_worker, 'publish.claimed', 'publication_job', j.id::text,
          jsonb_build_object('mode', j.mode, 'channel', j.channel, 'hash', cur_hash));
  return jsonb_build_object('ok', true, 'job_id', j.id, 'mode', j.mode, 'channel', j.channel,
                            'content_hash', cur_hash, 'payload', j.payload);
end $$;

