-- 0016: the credential store (0.5.5, decisions 2026-11-09).
--
-- Secrets are encrypted by Plenum before they reach this database: each
-- credential has its own data key (DEK) that encrypts the secret with
-- AES-GCM, and the DEK is itself encrypted ("wrapped") by the master key
-- (KEK), which lives outside the database (plenum.keystore). This database,
-- its dumps and its backups hold ciphertext only.
--
-- Nodes fetch the logins their own connections use, with a per-node token;
-- Plenum keeps only the token's SHA-256.

-- The master key the data keys are wrapped with: one row, the current one.
-- `check_blob` is a known value encrypted with it, so a wrong or missing key
-- file is reported as such instead of as a failed decryption deep inside a
-- request.
create table credential_kek (
    kid         text primary key,
    check_blob  bytea not null,
    created_at  timestamptz not null default now()
);

create table credential (
    id           uuid primary key,          -- set by Plenum: it is bound into the ciphertext
    name         text not null unique check (name ~ '^[a-z0-9][a-z0-9_-]*$'),
    kind         text not null default 'login' check (kind in ('login', 'token', 'certificate')),
    username     text,                      -- not secret; shown on the screens
    description  text,
    kid          text not null references credential_kek (kid),
    dek_wrapped  bytea not null,            -- nonce || AES-GCM(KEK, DEK)
    secret_ct    bytea not null,            -- nonce || AES-GCM(DEK, secret)
    set_by       text,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now()
);

-- Which login a connection uses. A credential in use cannot be removed.
alter table connection
    add column credential_id uuid references credential (id) on delete restrict;
create index connection_credential_idx on connection (credential_id);

create table node_token (
    id           uuid primary key default gen_random_uuid(),
    node_id      uuid not null references acquisition_node (id) on delete cascade,
    token_hash   bytea not null unique,     -- sha256 of the token; the token is shown once
    prefix       text not null,             -- the first characters, to tell tokens apart
    created_by   text,
    created_at   timestamptz not null default now(),
    last_used_at timestamptz,
    revoked_at   timestamptz
);
create index node_token_node_idx on node_token (node_id);

-- Every set, replace, remove and use of a secret, every node fetch (allowed
-- or denied), every token issued or revoked, every key rotation. Names, not
-- foreign keys, so the record outlives what it is about.
create table credential_event (
    id          bigserial primary key,
    at          timestamptz not null default now(),
    action      text not null check (action in (
                    'set', 'replace', 'update', 'remove', 'use', 'fetch', 'denied',
                    'token-issue', 'token-revoke', 'rotate-key', 'init-key')),
    credential  text,
    node        text,
    actor       text,
    detail      text
);
create index credential_event_at_idx on credential_event (at desc);
