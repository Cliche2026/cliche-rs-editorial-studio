-- Review 2, finding 6: brute-force protection for login and 2FA.
-- Failed attempts are counted per account and per client IP in a sliding window; too many lock the key for a while.
create table if not exists login_attempts (
  key text primary key,                    -- 'acct:<email>' or 'ip:<address>'
  failures int not null default 0,
  window_start timestamptz not null default now(),
  locked_until timestamptz
);
alter table login_attempts enable row level security;
-- a 2FA code is accepted once: the last used 30-second step is remembered
alter table app_users add column if not exists totp_last_step bigint;
