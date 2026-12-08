-- 0006_proposals
--
-- Draft's decision log. A proposal is one statement something thinks is
-- true, with how it got there and how sure it is; the operator accepts,
-- corrects or rejects it, in groups. The first proposals are about source
-- mappings (what a column is, what a room type means); later ones are about
-- discovered devices and points (operator-workflow.md). The proposal row IS
-- the decision: nothing is audited elsewhere.
--
-- An alias is what the engine learns: a token in some scope that a person
-- confirmed means a canonical value. Confirmations and rejections drive
-- confidence and auto-apply.
--
-- A source mapping is a confirmed, named recipe for loading one kind of
-- export (the TOML the mapped CSV adapter reads), kept in the database so an
-- agent on another host can use it by name.

set search_path = plenum, public;

create table proposal (
    id             bigserial primary key,
    scope          text not null,              -- a mapping draft name, a site, a device ...
    kind           text not null,              -- column_role | room_class | space_type | mapping_preset | ... (point_class, relationship later)
    subject        jsonb not null,             -- what it is about: {"column": "Room Type"} | {"value": "OR"} | {"preset": "..."}
    subject_id     uuid references entity (id),       -- when about an existing entity
    proposed       jsonb not null,             -- the value: {"role": "room_type"} | {"class": "rec:OperatingRoom"} | ...
    method         text not null,              -- alias_exact | alias_normalized | vocabulary | shape | preset | agent | ...
    evidence       jsonb,                      -- what the method saw
    group_key      text not null,              -- the unit of review
    confidence     real not null check (confidence >= 0 and confidence <= 1),
    status         text not null default 'pending'
                   check (status in ('pending', 'accepted', 'corrected', 'rejected', 'auto_applied', 'superseded')),
    decided        jsonb,                      -- the operator's value when corrected
    decided_by     text,
    decided_at     timestamptz,
    note           text,
    created_at     timestamptz not null default now()
);

create index proposal_scope_status_idx on proposal (scope, status, group_key);
-- one pending proposal per (scope, kind, subject): a rerun supersedes, never duplicates
create unique index proposal_pending_subject_idx on proposal (scope, kind, subject) where status = 'pending';

create table alias (
    id                 bigserial primary key,
    kind               text not null,          -- column_role | room_class | space_type | point_class ...
    scope              text not null default '',  -- '' = any; a vendor, an equipment class, a source system
    token              text not null,          -- normalized form
    canonical          jsonb not null,
    confirmations      integer not null default 0,
    rejections         integer not null default 0,
    learned_from       bigint references proposal (id),
    last_confirmed_at  timestamptz,
    unique (kind, scope, token)
);

create table source_mapping (
    name           text primary key,
    source_system  text not null,
    kind           text not null default 'locations' check (kind in ('locations', 'attributes')),
    toml           text not null,
    fingerprint    text[] not null default '{}',   -- the columns the mapping reads; for preset matching
    built_from     text,                           -- the proposal scope it was built from
    created_at     timestamptz not null default now(),
    updated_at     timestamptz not null default now()
);
