alter table articles add column if not exists design_spec jsonb not null default '{}'::jsonb;
alter table articles add column if not exists meta jsonb not null default '{}'::jsonb;
create index if not exists tasks_due on tasks(status, due_at);
create index if not exists publication_jobs_due on publication_jobs(state, scheduled_for);
