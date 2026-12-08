-- 0.11.4: a table that was shown is built by its plan id.
--
-- A dry run of an equipment table used to leave nothing behind, so building
-- it meant sending every row a second time: slow over MCP, and nothing held
-- the second copy to the one the operator read. The dry run now keeps the
-- table and how it was read (columns, type answers, defaults) as a plan;
-- `commit` with the plan id builds from that copy. A plan lasts a day, is
-- built once, and is deleted a week after it expires.
set search_path = plenum, public;

create table if not exists import_plan (
    id           text primary key,
    kind         text not null,
    payload      jsonb not null,
    created_by   text,
    created_at   timestamptz not null default now(),
    expires_at   timestamptz not null,
    committed_at timestamptz
);
