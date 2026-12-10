-- Cliché Editorial Studio — database-enforced rules:
-- content hashing, immutability, pipeline transitions, approval invalidation,
-- the publish gate and duplicate-publication protection.

-- ================================================================ hashing
create or replace function sha256_hex(t text) returns text language sql immutable as $$
  select encode(digest(coalesce(t, ''), 'sha256'), 'hex')
$$;

create or replace function article_version_hash_fields(v article_versions) returns jsonb language sql immutable as $$
  select jsonb_build_object(
    'headline', v.headline, 'subtitle', v.subtitle, 'intro', v.intro, 'body_md', v.body_md,
    'category_id', v.category_id, 'tags', to_jsonb(v.tags), 'seo_title', v.seo_title,
    'meta_description', v.meta_description, 'slug', v.slug, 'sources', v.sources,
    'internal_links', v.internal_links, 'extra', v.extra)
$$;

create or replace function article_versions_before_insert() returns trigger language plpgsql as $$
begin
  if new.version_no is null or new.version_no = 0 then
    select coalesce(max(version_no), 0) + 1 into new.version_no
      from article_versions where article_id = new.article_id;
  end if;
  new.content_hash := sha256_hex(article_version_hash_fields(new)::text);
  return new;
end $$;
create trigger article_versions_bi before insert on article_versions
  for each row execute function article_versions_before_insert();
create trigger article_versions_immutable before update on article_versions
  for each row execute function forbid_change();

-- the hash an approval signs for the website: text version + its active web images
create or replace function article_publish_hash(p_version uuid) returns text language sql stable as $$
  select sha256_hex(v.content_hash || '|' || coalesce((
      select string_agg(a.content_hash, ',' order by a.content_hash)
        from visual_assets a
       where a.article_id = v.article_id and a.active and a.social_post_id is null
         and a.format in ('web_featured', 'web_inline')), ''))
    from article_versions v where v.id = p_version
$$;

create or replace function social_post_hash(p_id uuid) returns text language sql stable as $$
  select sha256_hex(jsonb_build_object(
      'channel', s.channel, 'caption', s.caption, 'hashtags', to_jsonb(s.hashtags),
      'slides', s.slides, 'link_url', s.link_url,
      'assets', coalesce((select jsonb_agg(a.content_hash order by u.ord)
                            from unnest(s.asset_ids) with ordinality u(aid, ord)
                            join visual_assets a on a.id = u.aid), '[]'::jsonb))::text)
    from social_posts s where s.id = p_id
$$;

-- ================================================================ invalidation
create or replace function invalidate_article_approvals(p_article uuid, p_reason text) returns int
language plpgsql as $$
declare n int;
begin
  update approvals set valid = false, invalidated_reason = p_reason, invalidated_at = now()
   where article_id = p_article and content_type = 'article' and valid;
  get diagnostics n = row_count;
  update publication_jobs set state = 'cancelled', last_error = 'approval invalidated: ' || p_reason
   where article_id = p_article and content_type = 'article' and state = 'pending';
  if n > 0 then
    update articles set state = 'awaiting_approval', scheduled_for = null
     where id = p_article and state in ('approved', 'scheduled');
    insert into audit_logs(actor_kind, action, entity, entity_id, details)
    values ('system', 'approval.invalidated', 'article', p_article::text, jsonb_build_object('reason', p_reason, 'count', n));
  end if;
  return n;
end $$;

create or replace function article_versions_after_insert() returns trigger language plpgsql as $$
begin
  perform invalidate_article_approvals(new.article_id, 'new_version');
  update articles set current_version_id = new.id, title = new.headline where id = new.article_id;
  return new;
end $$;
create trigger article_versions_ai after insert on article_versions
  for each row execute function article_versions_after_insert();

create or replace function visual_assets_guard() returns trigger language plpgsql as $$
begin
  if tg_op = 'UPDATE' then
    if new.storage_path <> old.storage_path or new.content_hash <> old.content_hash
       or new.format <> old.format or new.article_id is distinct from old.article_id then
      raise exception 'visual asset content is immutable; create a new asset instead' using errcode = 'P0001';
    end if;
  end if;
  if tg_op = 'DELETE' then
    raise exception 'visual assets are deactivated, not deleted' using errcode = 'P0001';
  end if;
  return new;
end $$;
create trigger visual_assets_guard_t before update or delete on visual_assets
  for each row execute function visual_assets_guard();

create or replace function visual_assets_after_change() returns trigger language plpgsql as $$
begin
  if new.article_id is not null and new.social_post_id is null
     and (tg_op = 'INSERT' or new.active is distinct from old.active or new.alt_text is distinct from old.alt_text) then
    perform invalidate_article_approvals(new.article_id, 'asset_changed');
  end if;
  return new;
end $$;
create trigger visual_assets_ai after insert or update on visual_assets
  for each row execute function visual_assets_after_change();

create or replace function social_posts_before_write() returns trigger language plpgsql as $$
begin
  if tg_op = 'UPDATE' and (
       new.caption is distinct from old.caption or new.hashtags is distinct from old.hashtags
    or new.slides is distinct from old.slides or new.asset_ids is distinct from old.asset_ids
    or new.link_url is distinct from old.link_url) then
    new.version_no := old.version_no + 1;
    if old.state in ('approved', 'scheduled') then
      new.state := 'awaiting_approval';
      new.scheduled_for := null;
    end if;
  end if;
  return new;
end $$;
create trigger social_posts_bw before insert or update on social_posts
  for each row execute function social_posts_before_write();

create or replace function social_posts_after_write() returns trigger language plpgsql as $$
declare h text; n int;
begin
  h := social_post_hash(new.id);
  if h is distinct from new.content_hash then
    update social_posts set content_hash = h where id = new.id;  -- no content change -> no recursion of version bump
  end if;
  if tg_op = 'UPDATE' and new.version_no <> old.version_no then
    update approvals set valid = false, invalidated_reason = 'social_edited', invalidated_at = now()
     where social_post_id = new.id and valid;
    get diagnostics n = row_count;
    update publication_jobs set state = 'cancelled', last_error = 'approval invalidated: social_edited'
     where social_post_id = new.id and state = 'pending';
  end if;
  return new;
end $$;
create trigger social_posts_aw after insert or update of caption, hashtags, slides, asset_ids, link_url, version_no
  on social_posts for each row execute function social_posts_after_write();

-- ================================================================ pipeline transitions
create table pipeline_transitions (
  from_state pipeline_state not null,
  to_state pipeline_state not null,
  primary key (from_state, to_state)
);
insert into pipeline_transitions values
  ('planned','writing'), ('planned','failed'), ('planned','rejected'),
  ('writing','qc_review'), ('writing','failed'), ('writing','needs_human_decision'),
  ('qc_review','revision'), ('qc_review','visuals'), ('qc_review','awaiting_approval'),
  ('qc_review','rejected'), ('qc_review','needs_human_decision'), ('qc_review','failed'),
  ('revision','writing'), ('revision','qc_review'), ('revision','failed'), ('revision','needs_human_decision'),
  ('visuals','social_prep'), ('visuals','awaiting_approval'), ('visuals','failed'),
  ('social_prep','awaiting_approval'), ('social_prep','failed'),
  ('awaiting_approval','approved'), ('awaiting_approval','revision'), ('awaiting_approval','rejected'),
  ('awaiting_approval','qc_review'), ('awaiting_approval','visuals'),
  ('approved','scheduled'), ('approved','publishing'), ('approved','awaiting_approval'),
  ('scheduled','publishing'), ('scheduled','awaiting_approval'), ('scheduled','approved'),
  ('publishing','published'), ('publishing','failed'), ('publishing','scheduled'),
  ('rejected','planned'),
  ('failed','planned'), ('failed','writing'), ('failed','qc_review'), ('failed','awaiting_approval'),
  ('failed','scheduled'),
  ('needs_human_decision','revision'), ('needs_human_decision','awaiting_approval'),
  ('needs_human_decision','rejected'), ('needs_human_decision','writing');

create or replace function articles_state_guard() returns trigger language plpgsql as $$
begin
  if new.state = old.state then return new; end if;
  if not exists (select 1 from pipeline_transitions where from_state = old.state and to_state = new.state) then
    raise exception 'illegal pipeline transition % -> %', old.state, new.state using errcode = 'P0001';
  end if;
  if new.state in ('approved', 'scheduled', 'publishing') and not exists (
      select 1 from approvals a
       where a.article_id = new.id and a.content_type = 'article' and a.channel = 'website'
         and a.valid and a.decision = 'approved'
         and a.article_version_id = new.current_version_id
         and a.content_hash = article_publish_hash(new.current_version_id)) then
    raise exception 'article % cannot enter state % without a valid human approval of its current version', new.id, new.state
      using errcode = 'P0001';
  end if;
  if new.state = 'published' and not exists (
      select 1 from publications p where p.content_type = 'article' and p.content_key = new.id::text and p.channel = 'website') then
    raise exception 'article % cannot be marked published without a publication record', new.id using errcode = 'P0001';
  end if;
  return new;
end $$;
create trigger articles_state_guard_t before update of state on articles
  for each row execute function articles_state_guard();

create or replace function social_state_guard() returns trigger language plpgsql as $$
begin
  if new.state = old.state then return new; end if;
  if new.state in ('approved', 'scheduled', 'publishing') and not exists (
      select 1 from approvals a
       where a.social_post_id = new.id and a.valid and a.decision = 'approved'
         and a.social_version_no = new.version_no and a.content_hash = social_post_hash(new.id)) then
    raise exception 'social post % cannot enter state % without a valid human approval', new.id, new.state
      using errcode = 'P0001';
  end if;
  if new.state = 'published' and not exists (
      select 1 from publications p where p.content_type = 'social_post' and p.content_key = new.id::text) then
    raise exception 'social post % cannot be marked published without a publication record', new.id using errcode = 'P0001';
  end if;
  return new;
end $$;
create trigger social_state_guard_t before update of state on social_posts
  for each row execute function social_state_guard();

-- approvals: only users with approval rights; immutable except invalidation
create or replace function approvals_guard() returns trigger language plpgsql as $$
declare r user_role; editors_ok boolean;
begin
  if tg_op = 'INSERT' then
    select role into r from app_users where id = new.approver_id and active;
    select coalesce((value)::boolean, false) into editors_ok from settings where key = 'editors_can_approve';
    if r is null or not (r = 'owner' or (r = 'editor' and coalesce(editors_ok, false))) then
      raise exception 'user % is not allowed to make approval decisions', new.approver_id using errcode = 'P0001';
    end if;
    if new.content_type = 'article' then
      if new.content_hash <> article_publish_hash(new.article_version_id) then
        raise exception 'approval hash does not match article version content' using errcode = 'P0001';
      end if;
    else
      if new.content_hash <> social_post_hash(new.social_post_id) then
        raise exception 'approval hash does not match social post content' using errcode = 'P0001';
      end if;
    end if;
    if new.decision <> 'approved' then new.valid := false; end if;
    return new;
  end if;
  if tg_op = 'UPDATE' then
    if new.valid = false and old.valid = true
       and new.content_hash = old.content_hash and new.decision = old.decision
       and new.approver_id = old.approver_id and new.channel = old.channel then
      return new;    -- invalidation is the only permitted change
    end if;
    if new.scheduled_for is distinct from old.scheduled_for
       and new.valid = old.valid and new.content_hash = old.content_hash and new.decision = old.decision then
      return new;    -- rescheduling
    end if;
    raise exception 'approvals are immutable' using errcode = 'P0001';
  end if;
  raise exception 'approvals cannot be deleted' using errcode = 'P0001';
end $$;
create trigger approvals_guard_t before insert or update or delete on approvals
  for each row execute function approvals_guard();

-- ================================================================ publish gate
create or replace function channel_integration(p publish_channel) returns text language sql immutable as $$
  select case when p = 'website' then 'wordpress' else 'meta' end
$$;

create or replace function publication_jobs_guard() returns trigger language plpgsql as $$
begin
  if tg_op = 'DELETE' then
    raise exception 'publication jobs cannot be deleted' using errcode = 'P0001';
  end if;
  if tg_op = 'UPDATE' and new.state is distinct from old.state then
    if new.state = 'claimed' and coalesce(current_setting('studio.gate_job', true), '') <> new.id::text then
      raise exception 'publication jobs may only be claimed through claim_publication_job()' using errcode = 'P0001';
    end if;
    if new.state = 'succeeded' and coalesce(current_setting('studio.gate_job', true), '') <> new.id::text then
      raise exception 'publication jobs may only succeed through complete_publication_job()' using errcode = 'P0001';
    end if;
    if old.state = 'unknown' and new.state not in ('succeeded', 'failed', 'cancelled') then
      raise exception 'a job with unknown outcome must be reconciled before anything else' using errcode = 'P0001';
    end if;
    if old.state in ('succeeded', 'cancelled') then
      raise exception 'job % is final (%)', old.id, old.state using errcode = 'P0001';
    end if;
  end if;
  return new;
end $$;
create trigger publication_jobs_guard_t before update or delete on publication_jobs
  for each row execute function publication_jobs_guard();

create or replace function publications_guard() returns trigger language plpgsql as $$
begin
  if tg_op <> 'INSERT' then
    raise exception 'publications are append-only' using errcode = 'P0001';
  end if;
  if coalesce(current_setting('studio.gate_job', true), '') <> new.job_id::text then
    raise exception 'publications may only be recorded through complete_publication_job()' using errcode = 'P0001';
  end if;
  return new;
end $$;
create trigger publications_guard_t before insert or update or delete on publications
  for each row execute function publications_guard();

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
      'caption', s.caption, 'hashtags', to_jsonb(s.hashtags), 'slides', s.slides, 'link_url', s.link_url,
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
  fail_reason text;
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

-- called immediately before the external API request
create or replace function mark_publication_submitted(p_job uuid) returns void language plpgsql as $$
begin
  update publication_jobs set state = 'submitted' where id = p_job and state = 'claimed';
  if not found then raise exception 'job % is not claimed', p_job using errcode = 'P0001'; end if;
end $$;

create or replace function complete_publication_job(p_job uuid, p_external_id text, p_url text, p_response jsonb)
returns uuid language plpgsql as $$
declare j publication_jobs; a approvals; pub_id uuid;
begin
  select * into j from publication_jobs where id = p_job for update;
  if j.state not in ('claimed', 'submitted', 'unknown') then
    raise exception 'job % cannot complete from state %', p_job, j.state using errcode = 'P0001';
  end if;
  select * into a from approvals where id = j.approval_id;
  perform set_config('studio.gate_job', j.id::text, true);
  insert into publications(job_id, channel, content_type, content_key, content_hash, mode, external_id, external_url, response)
  values (j.id, j.channel, j.content_type, j.content_key, a.content_hash, j.mode, p_external_id, p_url, coalesce(p_response, '{}'))
  returning id into pub_id;
  update publication_jobs set state = 'succeeded', external_id = p_external_id, last_error = null where id = j.id;
  if j.content_type = 'article' then
    update articles set state = 'published' where id = j.article_id and state = 'publishing';
  else
    update social_posts set state = 'published' where id = j.social_post_id and state = 'publishing';
  end if;
  perform set_config('studio.gate_job', '', true);
  insert into audit_logs(actor_kind, action, entity, entity_id, details)
  values ('system', 'publish.completed', 'publication_job', j.id::text,
          jsonb_build_object('mode', j.mode, 'channel', j.channel, 'external_id', p_external_id, 'url', p_url));
  return pub_id;
end $$;

-- p_definite = true: the channel certainly did NOT publish (validation error, auth error before acceptance)
-- p_definite = false: outcome unknown (timeout, connection lost, 5xx after send) -> must be reconciled
create or replace function fail_publication_job(p_job uuid, p_error text, p_definite boolean) returns job_state
language plpgsql as $$
declare j publication_jobs; ns job_state;
begin
  select * into j from publication_jobs where id = p_job for update;
  if j.state not in ('claimed', 'submitted') then
    raise exception 'job % cannot fail from state %', p_job, j.state using errcode = 'P0001';
  end if;
  if not p_definite and j.state = 'submitted' then ns := 'unknown';
  else ns := 'failed'; end if;
  update publication_jobs set state = ns, last_error = p_error where id = j.id;
  if j.content_type = 'article' then
    update articles set state = 'failed' where id = j.article_id and state = 'publishing';
  else
    update social_posts set state = 'failed' where id = j.social_post_id and state = 'publishing';
  end if;
  insert into notifications(level, title, body, link)
  values ('error', case when ns = 'unknown' then 'Ishod objave nepoznat — potrebna provera' else 'Objava nije uspela' end,
          p_error, '/publishing');
  insert into audit_logs(actor_kind, action, entity, entity_id, details)
  values ('system', 'publish.failed', 'publication_job', j.id::text, jsonb_build_object('state', ns, 'error', p_error));
  return ns;
end $$;

-- retry a definitely-failed job (never an unknown one)
create or replace function retry_publication_job(p_job uuid) returns void language plpgsql as $$
declare j publication_jobs;
begin
  select * into j from publication_jobs where id = p_job for update;
  if j.state <> 'failed' then raise exception 'only failed jobs can be retried (state %)', j.state using errcode = 'P0001'; end if;
  if j.attempts >= j.max_attempts then raise exception 'job % reached max attempts', p_job using errcode = 'P0001'; end if;
  if j.last_error like 'gate:%' then raise exception 'gate refusals cannot be retried; approve again' using errcode = 'P0001'; end if;
  update publication_jobs set state = 'pending', last_error = null where id = j.id;
  if j.content_type = 'article' then
    update articles set state = 'scheduled' where id = j.article_id and state = 'failed';
  else
    update social_posts set state = 'scheduled' where id = j.social_post_id and state = 'failed';
  end if;
end $$;

-- submitted jobs that never reported back become 'unknown'
create or replace function sweep_stale_publication_jobs(p_minutes int default 10) returns int language plpgsql as $$
declare n int;
begin
  update publication_jobs set state = 'unknown', last_error = 'no confirmation within ' || p_minutes || ' min'
   where state = 'submitted' and updated_at < now() - make_interval(mins => p_minutes);
  get diagnostics n = row_count;
  return n;
end $$;

-- ================================================================ row level security
-- The Studio API is the only database client. RLS is enabled everywhere with no policies,
-- so Supabase's anon/authenticated roles (PostgREST) can read or write nothing.
do $$
declare t text;
begin
  for t in select tablename from pg_tables where schemaname = 'public' loop
    execute format('alter table public.%I enable row level security', t);
  end loop;
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on all tables in schema public from anon';
    execute 'revoke all on all functions in schema public from anon';
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    execute 'revoke all on all tables in schema public from authenticated';
    execute 'revoke all on all functions in schema public from authenticated';
  end if;
end $$;
