-- Owner 2026-12-15: "ugasni dnevni" — the daily horoscope is switched off (weekly and monthly stay).
-- The switch is settings.production.horoscope_daily (handlers.ensure_horoscope_task respects it); its 14:00 schedule
-- is removed from the Horoscope agent and daily tasks not started yet are cancelled.
update settings set value = jsonb_set(value, '{horoscope_daily}', 'false'::jsonb) where key = 'production';

update agent_versions set schedule = coalesce((select jsonb_agg(e) from jsonb_array_elements(schedule) e
                                               where e->>'task' <> 'horoscope_daily'), '[]'::jsonb)
 where schedule @> '[{"task": "horoscope_daily"}]'::jsonb;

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
