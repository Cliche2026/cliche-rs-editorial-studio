-- Cliché Editorial Studio — core schema
-- Plain PostgreSQL 15+ (works on Supabase or any self-hosted Postgres).
-- Requires extensions: pgcrypto, citext, pg_trgm, vector (pgvector).

create extension if not exists pgcrypto;
create extension if not exists citext;
create extension if not exists pg_trgm;
create extension if not exists vector;

-- ---------------------------------------------------------------- enums
create type user_role as enum ('owner', 'admin', 'editor', 'viewer');
create type agent_status as enum ('enabled', 'paused', 'disabled');
create type run_status as enum ('queued', 'running', 'succeeded', 'failed', 'blocked');
create type run_trigger as enum ('manual', 'test', 'schedule', 'workflow', 'compare');
create type integration_mode as enum ('disabled', 'test', 'live');
create type pipeline_state as enum (
  'planned', 'writing', 'qc_review', 'revision', 'visuals', 'social_prep',
  'awaiting_approval', 'approved', 'scheduled', 'publishing', 'published',
  'rejected', 'failed', 'needs_human_decision'
);
create type social_state as enum (
  'draft', 'awaiting_approval', 'approved', 'scheduled', 'publishing',
  'published', 'rejected', 'failed'
);
create type publish_channel as enum (
  'website', 'instagram_feed', 'instagram_carousel', 'instagram_story', 'facebook'
);
create type job_state as enum (
  'pending', 'claimed', 'submitted', 'succeeded', 'failed', 'cancelled', 'unknown'
);
create type approval_decision as enum ('approved', 'rejected', 'revision_requested');

-- ---------------------------------------------------------------- helpers
create or replace function touch_updated_at() returns trigger language plpgsql as $$
begin new.updated_at := now(); return new; end $$;

create or replace function forbid_change() returns trigger language plpgsql as $$
begin
  raise exception 'table % is immutable (% not allowed)', tg_table_name, tg_op
    using errcode = 'P0001';
end $$;

-- ---------------------------------------------------------------- access
create table app_users (
  id uuid primary key default gen_random_uuid(),
  email citext not null unique,
  name text not null,
  password_hash text not null,
  role user_role not null default 'viewer',
  locale text not null default 'sr' check (locale in ('sr', 'en')),
  totp_secret text,
  totp_enabled boolean not null default false,
  token_version int not null default 0,
  active boolean not null default true,
  last_login_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger app_users_touch before update on app_users for each row execute function touch_updated_at();

-- ---------------------------------------------------------------- settings
create table settings (
  key text primary key,
  value jsonb not null,
  updated_by uuid references app_users(id),
  updated_at timestamptz not null default now()
);

create table categories (
  id uuid primary key default gen_random_uuid(),
  kind text not null default 'category' check (kind in ('category', 'section')),
  slug text not null unique,
  name_sr text not null,
  name_en text not null,
  parent_id uuid references categories(id),
  wp_category_id int,
  description text not null default '',
  target_share numeric(5,2) not null default 0,   -- % of weekly output
  active boolean not null default true,
  sort int not null default 0,
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------- agents
create table agents (
  id uuid primary key default gen_random_uuid(),
  key text not null unique,
  number int not null unique,
  name_sr text not null,
  name_en text not null,
  role_sr text not null default '',
  role_en text not null default '',
  status agent_status not null default 'enabled',
  is_commercial boolean not null default false,
  active_version_id uuid,
  monthly_budget_eur numeric(10,2) not null default 0,
  daily_task_limit int not null default 20,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger agents_touch before update on agents for each row execute function touch_updated_at();

create table agent_versions (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references agents(id),
  version_no int not null,
  instructions text not null,
  provider text not null default 'mock',
  model text not null default 'mock-1',
  temperature numeric(3,2) not null default 0.7,
  max_output_tokens int not null default 4000,
  output_schema jsonb not null default '{}'::jsonb,
  data_sources jsonb not null default '[]'::jsonb,
  schedule jsonb not null default '[]'::jsonb,       -- [{cron, label, task}]
  settings jsonb not null default '{}'::jsonb,
  change_note text not null default '',
  restored_from uuid references agent_versions(id),
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  unique (agent_id, version_no)
);
create trigger agent_versions_immutable before update or delete on agent_versions
  for each row execute function forbid_change();
alter table agents add constraint agents_active_version_fk
  foreign key (active_version_id) references agent_versions(id);

create table agent_runs (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references agents(id),
  version_id uuid references agent_versions(id),
  trigger run_trigger not null,
  is_test boolean not null default false,
  status run_status not null default 'queued',
  task_id uuid,
  input jsonb not null default '{}'::jsonb,
  output jsonb,
  error text,
  provider text,
  model text,
  input_tokens int,
  output_tokens int,
  est_cost_eur numeric(12,6),
  actual_cost_eur numeric(12,6),
  duration_ms int,
  workflow_execution_id text,
  idempotency_key text unique,
  compare_group uuid,
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  started_at timestamptz,
  finished_at timestamptz
);
create index agent_runs_agent_idx on agent_runs(agent_id, created_at desc);

create table agent_feedback (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references agents(id),
  run_id uuid references agent_runs(id),
  article_id uuid,
  rating int check (rating between 1 and 5),
  comment text not null default '',
  status text not null default 'open' check (status in ('open', 'used', 'dismissed')),
  created_by uuid references app_users(id),
  created_at timestamptz not null default now()
);

create table instruction_proposals (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references agents(id),
  base_version_id uuid references agent_versions(id),
  proposed_instructions text not null,
  rationale text not null default '',
  proposed_by_run uuid references agent_runs(id),
  status text not null default 'pending' check (status in ('pending', 'accepted', 'rejected')),
  decided_by uuid references app_users(id),
  decided_at timestamptz,
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------- knowledge
create table kb_documents (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  kind text not null default 'guideline'
    check (kind in ('style_guide', 'brand', 'category_guide', 'example', 'policy', 'guideline', 'url', 'other')),
  category_id uuid references categories(id),
  agent_keys text[] not null default '{}',    -- empty = all agents
  current_version_id uuid,
  active boolean not null default true,
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger kb_documents_touch before update on kb_documents for each row execute function touch_updated_at();

create table kb_versions (
  id uuid primary key default gen_random_uuid(),
  doc_id uuid not null references kb_documents(id) on delete cascade,
  version_no int not null,
  body text not null,
  source_url text,
  change_note text not null default '',
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  unique (doc_id, version_no)
);
alter table kb_documents add constraint kb_current_fk foreign key (current_version_id) references kb_versions(id);

create table kb_chunks (
  id uuid primary key default gen_random_uuid(),
  doc_id uuid not null references kb_documents(id) on delete cascade,
  version_id uuid not null references kb_versions(id) on delete cascade,
  ord int not null,
  text text not null,
  embedding vector(1536),
  tsv tsvector generated always as (to_tsvector('simple', text)) stored
);
create index kb_chunks_tsv on kb_chunks using gin(tsv);
create index kb_chunks_trgm on kb_chunks using gin(text gin_trgm_ops);

-- ---------------------------------------------------------------- sources / trends
create table sources (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  url text not null unique,
  kind text not null default 'rss' check (kind in ('rss', 'web', 'api')),
  language text not null default 'en',
  region text not null default 'international',
  category_hint text,
  trust int not null default 3 check (trust between 1 and 5),
  enabled boolean not null default true,
  last_fetched_at timestamptz,
  last_status text,
  created_at timestamptz not null default now()
);

create table source_items (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null references sources(id) on delete cascade,
  url text not null,
  url_hash text not null unique,
  title text not null,
  summary text not null default '',      -- headline + short summary only, never full text
  published_at timestamptz,
  fetched_at timestamptz not null default now(),
  is_simulated boolean not null default false,
  used_in_topic uuid
);
create index source_items_fetched on source_items(fetched_at desc);

-- archive of existing cliche.rs articles (read-only import) for duplicate detection
create table wp_archive (
  id uuid primary key default gen_random_uuid(),
  wp_post_id int unique,
  title text not null,
  slug text,
  url text,
  categories text[] not null default '{}',
  excerpt text not null default '',
  published_at timestamptz,
  is_simulated boolean not null default false,
  embedding vector(1536),
  imported_at timestamptz not null default now()
);
create index wp_archive_trgm on wp_archive using gin(title gin_trgm_ops);

create table topics (
  id uuid primary key default gen_random_uuid(),
  headline text not null,
  category_id uuid references categories(id),
  section_id uuid references categories(id),
  angle text not null default '',
  description text not null default '',
  sources jsonb not null default '[]'::jsonb,   -- [{url,title,published_at,publication}]
  relevance_score int, trend_score int, seo_score int, social_score int, local_score int,
  originality text not null default '',
  originality_score int,
  recommended_date date,
  est_cost_eur numeric(10,4),
  duplicate_of text,
  duplicate_score numeric(5,3),
  status text not null default 'nominated'
    check (status in ('nominated', 'selected', 'rejected', 'deferred', 'used')),
  decided_by_kind text check (decided_by_kind in ('user', 'agent')),
  decided_by uuid references app_users(id),
  decision_note text not null default '',
  run_id uuid references agent_runs(id),
  is_test boolean not null default false,
  created_at timestamptz not null default now()
);
create index topics_created on topics(created_at desc);
create index topics_headline_trgm on topics using gin(headline gin_trgm_ops);

-- ---------------------------------------------------------------- planning
create table editorial_plans (
  id uuid primary key default gen_random_uuid(),
  period text not null check (period in ('day', 'week', 'month')),
  plan_date date not null,
  summary text not null default '',
  notes jsonb not null default '{}'::jsonb,
  run_id uuid references agent_runs(id),
  is_test boolean not null default false,
  created_at timestamptz not null default now()
);
create index editorial_plans_date on editorial_plans(plan_date desc);

create table tasks (
  id uuid primary key default gen_random_uuid(),
  plan_id uuid references editorial_plans(id),
  topic_id uuid references topics(id),
  agent_key text not null,
  kind text not null,      -- article, horoscope_daily, horoscope_weekly, horoscope_monthly, horoscope_yearly, horoscope_love, visuals, social, report
  category_id uuid references categories(id),
  brief jsonb not null default '{}'::jsonb,
  priority int not null default 3 check (priority between 1 and 5),   -- 1 = highest
  due_at timestamptz,
  status text not null default 'pending'
    check (status in ('pending', 'in_progress', 'done', 'failed', 'cancelled')),
  article_id uuid,
  attempts int not null default 0,
  last_error text,
  assigned_by text not null default 'agent',
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger tasks_touch before update on tasks for each row execute function touch_updated_at();
create index tasks_status on tasks(status, agent_key);
alter table agent_runs add constraint agent_runs_task_fk foreign key (task_id) references tasks(id);

-- ---------------------------------------------------------------- content
create table articles (
  id uuid primary key default gen_random_uuid(),
  kind text not null default 'article'
    check (kind in ('article', 'horoscope', 'interview', 'select', 'edit')),
  title text not null,
  category_id uuid references categories(id),
  section_id uuid references categories(id),
  topic_id uuid references topics(id),
  task_id uuid references tasks(id),
  state pipeline_state not null default 'planned',
  current_version_id uuid,
  revision_count int not null default 0,
  scheduled_for timestamptz,
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger articles_touch before update on articles for each row execute function touch_updated_at();
create index articles_state on articles(state);
alter table tasks add constraint tasks_article_fk foreign key (article_id) references articles(id);
alter table agent_feedback add constraint feedback_article_fk foreign key (article_id) references articles(id);

create table article_versions (
  id uuid primary key default gen_random_uuid(),
  article_id uuid not null references articles(id) on delete cascade,
  version_no int not null,
  author_kind text not null check (author_kind in ('agent', 'human')),
  author_agent_key text,
  author_user_id uuid references app_users(id),
  run_id uuid references agent_runs(id),
  headline text not null,
  subtitle text not null default '',
  intro text not null default '',
  body_md text not null default '',
  category_id uuid references categories(id),
  tags text[] not null default '{}',
  seo_title text not null default '',
  meta_description text not null default '',
  slug text not null default '',
  sources jsonb not null default '[]'::jsonb,
  internal_links jsonb not null default '[]'::jsonb,
  visual_brief text not null default '',
  social_angle text not null default '',
  extra jsonb not null default '{}'::jsonb,
  change_note text not null default '',
  content_hash text not null default '',
  created_at timestamptz not null default now(),
  unique (article_id, version_no)
);
alter table articles add constraint articles_current_fk foreign key (current_version_id) references article_versions(id);

create table quality_reviews (
  id uuid primary key default gen_random_uuid(),
  article_version_id uuid not null references article_versions(id) on delete cascade,
  run_id uuid references agent_runs(id),
  scores jsonb not null default '{}'::jsonb,
  issues jsonb not null default '[]'::jsonb,
  deterministic_checks jsonb not null default '[]'::jsonb,
  risk_level text not null default 'low' check (risk_level in ('low', 'medium', 'high')),
  recommendation text not null check (recommendation in ('pass', 'revise', 'reject')),
  blocking boolean not null default false,
  summary text not null default '',
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------- visuals
create table design_templates (
  id uuid primary key default gen_random_uuid(),
  key text not null unique,
  name text not null,
  format text not null,     -- web_featured, ig_post, ig_carousel, ig_story, fb_post, horoscope_ig, sponsored_ig ...
  width int not null,
  height int not null,
  engine text not null default 'internal' check (engine in ('internal', 'canva')),
  canva_brand_template_id text,
  layout jsonb not null default '{}'::jsonb,
  active boolean not null default true,
  version int not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger design_templates_touch before update on design_templates for each row execute function touch_updated_at();

create table visual_assets (
  id uuid primary key default gen_random_uuid(),
  article_id uuid references articles(id) on delete cascade,
  social_post_id uuid,
  template_id uuid references design_templates(id),
  format text not null,
  width int, height int,
  storage_path text not null,
  mime text not null default 'image/png',
  origin text not null check (origin in ('template_render', 'ai_generated', 'canva', 'owner_upload', 'licensed', 'placeholder')),
  license text not null default '',
  credit text not null default '',
  alt_text text not null default '',
  content_hash text not null,
  is_primary boolean not null default false,
  active boolean not null default true,
  run_id uuid references agent_runs(id),
  created_at timestamptz not null default now()
);
create index visual_assets_article on visual_assets(article_id);

-- ---------------------------------------------------------------- social
create table social_posts (
  id uuid primary key default gen_random_uuid(),
  article_id uuid references articles(id) on delete cascade,
  channel publish_channel not null check (channel <> 'website'),
  caption text not null default '',
  hashtags text[] not null default '{}',
  slides jsonb not null default '[]'::jsonb,      -- carousel / story frames text
  asset_ids uuid[] not null default '{}',
  link_url text,
  state social_state not null default 'draft',
  version_no int not null default 1,
  content_hash text not null default '',
  scheduled_for timestamptz,
  run_id uuid references agent_runs(id),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger social_posts_touch before update on social_posts for each row execute function touch_updated_at();
alter table visual_assets add constraint visual_assets_social_fk foreign key (social_post_id) references social_posts(id) on delete set null;

-- ---------------------------------------------------------------- approvals & publishing
create table approvals (
  id uuid primary key default gen_random_uuid(),
  content_type text not null check (content_type in ('article', 'social_post')),
  article_id uuid references articles(id),
  article_version_id uuid references article_versions(id),
  social_post_id uuid references social_posts(id),
  social_version_no int,
  channel publish_channel not null,
  content_hash text not null,
  decision approval_decision not null,
  comment text not null default '',
  approver_id uuid not null references app_users(id),
  scheduled_for timestamptz,
  valid boolean not null default true,
  invalidated_reason text,
  invalidated_at timestamptz,
  created_at timestamptz not null default now(),
  check ((content_type = 'article' and article_version_id is not null)
      or (content_type = 'social_post' and social_post_id is not null))
);
create index approvals_article on approvals(article_id) where valid;
create index approvals_social on approvals(social_post_id) where valid;

create table publication_jobs (
  id uuid primary key default gen_random_uuid(),
  channel publish_channel not null,
  content_type text not null check (content_type in ('article', 'social_post')),
  article_id uuid references articles(id),
  article_version_id uuid references article_versions(id),
  social_post_id uuid references social_posts(id),
  approval_id uuid not null references approvals(id),
  content_key text not null,               -- stable id of the content item (article or social post)
  idempotency_key text not null unique,
  mode text not null check (mode in ('simulated', 'live')),
  state job_state not null default 'pending',
  scheduled_for timestamptz not null default now(),
  attempts int not null default 0,
  max_attempts int not null default 3,
  last_error text,
  claimed_at timestamptz,
  claimed_by text,
  payload jsonb,
  external_id text,
  created_by uuid references app_users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger publication_jobs_touch before update on publication_jobs for each row execute function touch_updated_at();
-- only one open job per channel+content+mode at any time
create unique index publication_jobs_one_open on publication_jobs(channel, content_key, mode)
  where state in ('pending', 'claimed', 'submitted', 'unknown');

create table publications (
  id uuid primary key default gen_random_uuid(),
  job_id uuid not null unique references publication_jobs(id),
  channel publish_channel not null,
  content_type text not null,
  content_key text not null,
  content_hash text not null,
  mode text not null check (mode in ('simulated', 'live')),
  external_id text,
  external_url text,
  response jsonb not null default '{}'::jsonb,
  published_at timestamptz not null default now(),
  unique (channel, content_key, mode)
);

-- ---------------------------------------------------------------- measurement & costs
create table analytics_metrics (
  id bigserial primary key,
  source text not null,           -- ga4, gsc, meta, wordpress, internal
  metric text not null,
  dimension text not null default 'total',
  dimension_value text not null default '',
  date date not null,
  value numeric,                  -- NULL = unavailable, never 0
  is_simulated boolean not null default false,
  fetched_at timestamptz not null default now(),
  unique (source, metric, dimension, dimension_value, date, is_simulated)
);

create table reports (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('daily', 'weekly', 'monthly')),
  period_start date not null,
  period_end date not null,
  summary text not null default '',
  highlights jsonb not null default '[]'::jsonb,
  recommendations jsonb not null default '[]'::jsonb,
  run_id uuid references agent_runs(id),
  is_test boolean not null default false,
  created_at timestamptz not null default now()
);

create table model_prices (
  id uuid primary key default gen_random_uuid(),
  provider text not null,
  model text not null,
  kind text not null default 'text' check (kind in ('text', 'image', 'embedding')),
  input_per_m_usd numeric(12,4) not null default 0,
  cached_input_per_m_usd numeric(12,4) not null default 0,
  output_per_m_usd numeric(12,4) not null default 0,
  batch_discount numeric(4,2) not null default 0.5,
  per_image_usd numeric(10,4),
  tier text,                       -- cheap / mid / strong
  verified_at date,
  source_url text,
  active boolean not null default true,
  unique (provider, model)
);

create table budget_reservations (
  id uuid primary key default gen_random_uuid(),
  run_id uuid references agent_runs(id),
  agent_key text not null,
  amount_eur numeric(12,6) not null,
  status text not null default 'held' check (status in ('held', 'settled', 'released')),
  created_at timestamptz not null default now(),
  settled_at timestamptz
);

create table cost_events (
  id uuid primary key default gen_random_uuid(),
  run_id uuid references agent_runs(id),
  agent_key text,
  provider text not null,
  model text,
  kind text not null check (kind in ('llm', 'image', 'embedding', 'infra', 'tool', 'other')),
  units jsonb not null default '{}'::jsonb,
  est_cost_eur numeric(12,6),
  cost_eur numeric(12,6) not null,
  is_test boolean not null default false,     -- mock provider calls are recorded at 0 with is_test
  note text not null default '',
  created_at timestamptz not null default now()
);
create index cost_events_created on cost_events(created_at);

-- ---------------------------------------------------------------- integrations & ops
create table integrations (
  key text primary key,            -- wordpress, meta, canva, openai, anthropic, ga4, gsc, telegram, smtp, n8n
  name text not null,
  mode integration_mode not null default 'test',
  config jsonb not null default '{}'::jsonb,       -- non-secret configuration only
  secret_names text[] not null default '{}',       -- env var names; values never stored here
  is_publishing boolean not null default false,
  live_authorized_by uuid references app_users(id),
  live_authorized_at timestamptz,
  status text not null default 'not_configured',
  last_check_at timestamptz,
  last_error text,
  updated_at timestamptz not null default now()
);

create table workflow_executions (
  id uuid primary key default gen_random_uuid(),
  workflow text not null,
  execution_id text,
  idempotency_key text not null unique,
  status text not null default 'running' check (status in ('running', 'succeeded', 'failed')),
  payload jsonb not null default '{}'::jsonb,
  result jsonb,
  error text,
  cost_eur numeric(12,6),
  started_at timestamptz not null default now(),
  finished_at timestamptz
);

create table notifications (
  id uuid primary key default gen_random_uuid(),
  level text not null default 'info' check (level in ('info', 'warning', 'error', 'success')),
  title text not null,
  body text not null default '',
  link text,
  user_id uuid references app_users(id),
  read_at timestamptz,
  created_at timestamptz not null default now()
);

create table audit_logs (
  id bigserial primary key,
  actor_kind text not null check (actor_kind in ('user', 'agent', 'system', 'workflow')),
  actor_id text,
  action text not null,
  entity text,
  entity_id text,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create trigger audit_logs_append_only before update or delete on audit_logs
  for each row execute function forbid_change();

-- ---------------------------------------------------------------- horoscope reference data
create table zodiac_signs (
  key text primary key,
  ord int not null unique,
  name_sr text not null,
  name_en text not null,
  date_range text not null,
  element text not null,
  modality text not null,
  ruler text not null,
  traits jsonb not null default '[]'::jsonb
);

create table ephemeris_snapshots (
  day date primary key,
  data jsonb not null,
  computed_at timestamptz not null default now()
);
