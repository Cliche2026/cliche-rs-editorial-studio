-- Owner rule 2026-12-12: texts are written only for topics the owner picked.
-- One-time clean-up: writer tasks that the Editor-in-Chief agent created itself and that have not started are cancelled,
-- and their topics go back to the owner's list. Texts already written stay for the owner's review.
update topics t set status = 'nominated', decided_by_kind = null, decision_note = 'vraćeno: čeka izbor vlasnika'
  from tasks k
 where k.topic_id = t.id and k.kind = 'article' and k.assigned_by = 'agent' and k.status = 'pending'
   and t.status = 'selected' and t.decided_by_kind = 'agent';
update tasks set status = 'cancelled', last_error = 'otkazano: temu nije izabrao vlasnik'
 where kind = 'article' and assigned_by = 'agent' and status = 'pending';

-- Owner decision 2026-12-12: no weekly or monthly editorial plan. A new Editor-in-Chief version without those
-- schedule entries becomes active (versions are immutable, so the old one stays in history).
do $$
declare a agents; v agent_versions; nid uuid;
begin
  select * into a from agents where key = 'editor_in_chief';
  if a.id is null then return; end if;
  select * into v from agent_versions where id = a.active_version_id;
  if v.id is null or not exists (select 1 from jsonb_array_elements(v.schedule) e
                                  where e->>'task' in ('weekly_plan', 'monthly_plan')) then
    return;
  end if;
  insert into agent_versions(agent_id, version_no, instructions, provider, model, temperature, max_output_tokens,
                             output_schema, data_sources, schedule, settings, change_note, restored_from)
  select v.agent_id, (select max(version_no) + 1 from agent_versions where agent_id = v.agent_id), v.instructions,
         v.provider, v.model, v.temperature, v.max_output_tokens, v.output_schema, v.data_sources,
         coalesce((select jsonb_agg(e) from jsonb_array_elements(v.schedule) e
                    where e->>'task' not in ('weekly_plan', 'monthly_plan')), '[]'::jsonb),
         v.settings, 'Uklonjeni nedeljni i mesečni plan (odluka vlasnika)', v.id
  returning id into nid;
  update agents set active_version_id = nid where id = a.id;
end $$;
