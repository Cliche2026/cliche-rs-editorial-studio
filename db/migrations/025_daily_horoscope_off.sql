-- Owner 2026-12-15: "ugasni dnevni" — the daily horoscope is switched off (weekly and monthly stay).
-- The switch is settings.production.horoscope_daily (handlers.ensure_horoscope_task respects it); its 14:00 schedule
-- is removed from the Horoscope agent and daily tasks not started yet are cancelled.
update settings set value = jsonb_set(value, '{horoscope_daily}', 'false'::jsonb) where key = 'production';

-- agent_versions is immutable (trigger forbid_change): the first version of this file UPDATEd it, the migration failed
-- on the server and the API did not start (502, 2026-12-16 v2026.12.16-3). A new version without the daily schedule is
-- added instead and made active, as every other instruction change is.
with cur as (
  select v.agent_id, v.instructions, v.provider, v.model, v.temperature, v.max_output_tokens, v.output_schema,
         v.data_sources, v.schedule, v.settings
    from agents a join agent_versions v on v.id = a.active_version_id
   where v.schedule @> '[{"task": "horoscope_daily"}]'::jsonb
), ins as (
  insert into agent_versions(agent_id, version_no, instructions, provider, model, temperature, max_output_tokens,
                             output_schema, data_sources, schedule, settings, change_note)
  select c.agent_id, (select max(x.version_no) + 1 from agent_versions x where x.agent_id = c.agent_id),
         c.instructions, c.provider, c.model, c.temperature, c.max_output_tokens, c.output_schema, c.data_sources,
         coalesce((select jsonb_agg(e) from jsonb_array_elements(c.schedule) e where e->>'task' <> 'horoscope_daily'),
                  '[]'::jsonb),
         c.settings, 'Dnevni horoskop isključen (raspored bez dnevnog) — 2026-12-15'
    from cur c
  returning id, agent_id
)
update agents set active_version_id = ins.id from ins where agents.id = ins.agent_id;

update tasks set status = 'cancelled' where kind = 'horoscope_daily' and status = 'pending';

-- Owner 2026-12-15: "napravi sada jedan šaljivi horoskop" — one humorous weekly horoscope (for the coming Monday)
-- is queued and made right after this release is installed, unless that week already has one.
insert into tasks(agent_key, kind, category_id, brief, priority, due_at)
select 'horoscope', 'horoscope_weekly', (select id from categories where slug = 'horoskop'),
       jsonb_build_object('date', w.monday::text, 'period', 'weekly'), 1, now()
  from (select d + (8 - extract(isodow from d)::int) monday
          from (select (now() at time zone 'Europe/Belgrade')::date d) t) w
 where exists (select 1 from agents where key = 'horoscope')
   and not exists (select 1 from tasks where kind = 'horoscope_weekly' and brief->>'date' = w.monday::text
                   and status <> 'cancelled');
