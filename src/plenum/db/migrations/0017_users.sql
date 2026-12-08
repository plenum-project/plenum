-- 0017: sign-in (0.5.6, decisions 2026-11-09).
--
-- Plenum's own accounts: Argon2id password hashes, three roles, server-side
-- sessions whose cookie value is never stored (only its SHA-256), and a
-- trail of every sign-in, failure and account change. Identity-provider
-- sign-in (OIDC) can be added later beside this; it does not replace it.

create table app_user (
    id            uuid primary key default gen_random_uuid(),
    username      text not null unique check (username ~ '^[a-z0-9][a-z0-9._-]*$'),
    display_name  text,
    role          text not null check (role in ('admin', 'operator', 'viewer')),
    password_hash text not null,           -- Argon2id, PHC string
    created_by    text,
    created_at    timestamptz not null default now(),
    password_changed_at timestamptz not null default now(),
    disabled_at   timestamptz,
    last_login_at timestamptz
);

create table user_session (
    id            uuid primary key default gen_random_uuid(),
    user_id       uuid not null references app_user (id) on delete cascade,
    token_hash    bytea not null unique,   -- sha256 of the cookie value
    created_at    timestamptz not null default now(),
    last_seen_at  timestamptz not null default now(),
    expires_at    timestamptz not null,    -- absolute limit
    ip            text,
    user_agent    text
);
create index user_session_user_idx on user_session (user_id);

create table auth_event (
    id        bigserial primary key,
    at        timestamptz not null default now(),
    action    text not null check (action in (
                  'login', 'login-failed', 'login-throttled', 'logout', 'user-add',
                  'user-change', 'password-change', 'password-reset', 'sessions-revoked')),
    username  text,
    actor     text,
    ip        text,
    detail    text
);
create index auth_event_at_idx on auth_event (at desc);
create index auth_event_failed_idx on auth_event (action, at) where action = 'login-failed';
