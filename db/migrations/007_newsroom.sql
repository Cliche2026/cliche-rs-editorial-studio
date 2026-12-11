-- Newsroom ("Redakcija"): tasks and instructions the owner gives agents at the meeting table.
create table if not exists owner_requests (
  id uuid primary key default gen_random_uuid(),
  agent_key text not null,
  kind text not null check (kind in ('article', 'directive', 'action')),
  text text not null default '',
  status text not null default 'open' check (status in ('open', 'done', 'failed', 'cancelled')),
  task_id uuid references tasks(id),
  result text not null default '',
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  done_at timestamptz
);
create index if not exists owner_requests_agent on owner_requests(agent_key, created_at desc);

-- A meeting at the table: topics presented -> owner picks -> team works -> presentation for approval.
create table if not exists meetings (
  id uuid primary key default gen_random_uuid(),
  status text not null default 'topics' check (status in ('topics', 'working', 'presentation', 'done', 'cancelled')),
  topic_ids uuid[] not null default '{}',
  task_ids uuid[] not null default '{}',
  note text not null default '',
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  assigned_at timestamptz,
  finished_at timestamptz
);
create index if not exists meetings_created on meetings(created_at desc);
