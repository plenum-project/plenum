-- 0.13.0: access tokens — the sign-in for the MCP endpoint over HTTP.
--
-- A user makes a token for an AI client (Claude Desktop, Codex, a script).
-- The client sends it with every call to /mcp; Plenum finds the user and
-- applies that user's role as it is at that moment. The token is shown once:
-- only its SHA-256 is kept, with its first characters to tell tokens apart.
-- Every token expires; a disabled user's tokens stop with the account.
set search_path = plenum, public;

create table access_token (
    id           uuid primary key default gen_random_uuid(),
    user_id      uuid not null references app_user (id) on delete cascade,
    name         text not null check (btrim(name) <> ''),
    token_hash   bytea not null unique,
    prefix       text not null,
    created_at   timestamptz not null default now(),
    expires_at   timestamptz not null,
    last_used_at timestamptz,
    last_used_ip text,
    revoked_at   timestamptz,
    revoked_by   text
);
create index access_token_user_idx on access_token (user_id);

alter table auth_event drop constraint auth_event_action_check;
alter table auth_event add constraint auth_event_action_check check (action in (
    'login', 'login-failed', 'login-throttled', 'logout', 'user-add',
    'user-change', 'password-change', 'password-reset', 'sessions-revoked',
    'token-create', 'token-revoke', 'token-refused'));
