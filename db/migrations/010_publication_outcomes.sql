-- Review findings N03, N04, N07 (2026-12-12).
-- * An unknown outcome is not a failure: the content stays 'publishing' (shown as "being checked") until a
--   reconcile confirms success or failure. Before, it went to 'failed', and a later confirmed success left the job
--   succeeded while the article / social post stayed 'failed'.
-- * complete_publication_job brings content to 'published' also from 'failed' when the job's outcome had been
--   unknown (rows left behind by the old behaviour). Approval checks, transitions and one-publication rules stay.
-- * resolve_unknown_publication_job: a reconcile that CONFIRMS nothing was published (or only part of a Story)
--   moves the job to 'failed', which is the only state a controlled retry starts from.
-- * publication_jobs.progress: per-step record (Instagram container ids, published Story frames), so an
--   interrupted multi-frame Story resumes without publishing a frame twice.

alter table publication_jobs add column if not exists progress jsonb not null default '{}'::jsonb;

-- only a job whose outcome was unknown may bring failed content to published
insert into pipeline_transitions values ('failed', 'published') on conflict do nothing;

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
  if ns = 'failed' then  -- unknown: content stays 'publishing' until reconciled
    if j.content_type = 'article' then
      update articles set state = 'failed' where id = j.article_id and state = 'publishing';
    else
      update social_posts set state = 'failed' where id = j.social_post_id and state = 'publishing';
    end if;
  end if;
  insert into notifications(level, title, body, link)
  values ('error', case when ns = 'unknown' then 'Ishod objave nepoznat — potrebna provera' else 'Objava nije uspela' end,
          p_error, '/publishing');
  insert into audit_logs(actor_kind, action, entity, entity_id, details)
  values ('system', 'publish.failed', 'publication_job', j.id::text, jsonb_build_object('state', ns, 'error', p_error));
  return ns;
end $$;

create or replace function resolve_unknown_publication_job(p_job uuid, p_error text) returns void language plpgsql as $$
declare j publication_jobs;
begin
  select * into j from publication_jobs where id = p_job for update;
  if j.state <> 'unknown' then
    raise exception 'job % is not in unknown state (%)', p_job, j.state using errcode = 'P0001';
  end if;
  update publication_jobs set state = 'failed', last_error = p_error where id = j.id;
  if j.content_type = 'article' then
    update articles set state = 'failed' where id = j.article_id and state = 'publishing';
  else
    update social_posts set state = 'failed' where id = j.social_post_id and state = 'publishing';
  end if;
  insert into audit_logs(actor_kind, action, entity, entity_id, details)
  values ('system', 'publish.confirmed_not_published', 'publication_job', j.id::text, jsonb_build_object('error', p_error));
end $$;

create or replace function complete_publication_job(p_job uuid, p_external_id text, p_url text, p_response jsonb)
returns uuid language plpgsql as $$
declare j publication_jobs; a approvals; pub_id uuid; was_unknown boolean;
begin
  select * into j from publication_jobs where id = p_job for update;
  if j.state not in ('claimed', 'submitted', 'unknown') then
    raise exception 'job % cannot complete from state %', p_job, j.state using errcode = 'P0001';
  end if;
  was_unknown := j.state = 'unknown';
  select * into a from approvals where id = j.approval_id;
  perform set_config('studio.gate_job', j.id::text, true);
  insert into publications(job_id, channel, content_type, content_key, content_hash, mode, external_id, external_url, response)
  values (j.id, j.channel, j.content_type, j.content_key, a.content_hash, j.mode, p_external_id, p_url, coalesce(p_response, '{}'))
  returning id into pub_id;
  update publication_jobs set state = 'succeeded', external_id = p_external_id, last_error = null where id = j.id;
  if j.content_type = 'article' then
    update articles set state = 'published' where id = j.article_id
       and (state = 'publishing' or (was_unknown and state = 'failed'));
  else
    update social_posts set state = 'published' where id = j.social_post_id
       and (state = 'publishing' or (was_unknown and state = 'failed'));
  end if;
  perform set_config('studio.gate_job', '', true);
  insert into audit_logs(actor_kind, action, entity, entity_id, details)
  values ('system', 'publish.completed', 'publication_job', j.id::text,
          jsonb_build_object('mode', j.mode, 'channel', j.channel, 'external_id', p_external_id, 'url', p_url,
                             'after_unknown', was_unknown));
  return pub_id;
end $$;
