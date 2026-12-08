-- 0004_load_runs
--
-- Change detection for re-runnable loads (R-4). Each load from a source is
-- a `load_run`. An identifier records when its source last listed it; one
-- the source stops listing is flagged `missing_since`, never deleted. A
-- renovation that removes rooms becomes a review list, not a silent loss.

set search_path = plenum, public;

create table load_run (
    id            bigserial primary key,
    source_system text not null references source_system (code),
    source_ref    text,                         -- file name, export id ...
    started_at    timestamptz not null default now(),
    finished_at   timestamptz,
    created       integer not null default 0,
    updated       integer not null default 0,
    unchanged     integer not null default 0,
    missing       integer not null default 0,
    reinstated    integer not null default 0
);

alter table identifier
    add column last_seen_run  bigint references load_run (id),
    add column last_seen_at   timestamptz,
    add column missing_since  timestamptz;

create index identifier_missing_idx on identifier (source_system) where missing_since is not null;

-- Entities a source used to list and no longer does.
create view missing_from_source as
select i.source_system, i.external_id, i.missing_since, e.id as entity_id, e.name, b.curie
from identifier i
join entity e on e.id = i.entity_id
join brick_class b on b.iri = e.brick_class
where i.missing_since is not null;
