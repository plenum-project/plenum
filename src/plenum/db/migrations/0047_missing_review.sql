-- 0.18.6: a missing flag says which load set it, and a person can answer it.
--
-- An identifier is flagged `missing_since` when a load of its source covers
-- its place and does not list it (0004). The completeness check that counts
-- those says it "closes by a review decision (retire, or confirm the source
-- export was partial)" — and until now there was no way to make that
-- decision: only a later load that listed the location again cleared it. A
-- one-building file loaded as a site's building list flagged the site's
-- other 38 buildings, and nobody could say "they are still there".
--
-- Two things are added. The flag records the load that set it, so "what did
-- run 47 flag" has an answer and can be undone as one. And the answer a
-- person gives is kept: who, when, why, and what the flag was.
set search_path = plenum, public;

alter table identifier
    add column missing_run bigint references load_run (id) on delete set null;

-- A flag and its load are written in one transaction, so they share a
-- timestamp: the flags already there find their run by it.
update identifier i set missing_run = r.id
from load_run r
where i.missing_since is not null
  and r.source_system = i.source_system
  and r.started_at = i.missing_since;

drop view missing_from_source;
create view missing_from_source as
select i.source_system, i.external_id, i.missing_since, e.id as entity_id, e.name, b.curie,
       i.missing_run
from identifier i
join entity e on e.id = i.entity_id
join brick_class b on b.iri = e.brick_class
where i.missing_since is not null;

-- What a person said about a flag. `still_there`: the source file was not
-- the whole list; the flag is taken off. (To retire a location, remove it:
-- a removed location is not counted as unreviewed.)
create table missing_review (
    id            bigserial primary key,
    entity_id     uuid not null references entity (id) on delete cascade,
    source_system text not null,
    external_id   text not null,
    missing_since timestamptz not null,
    missing_run   bigint references load_run (id) on delete set null,
    decision      text not null check (decision in ('still_there')),
    decided_by    text,
    note          text,
    decided_at    timestamptz not null default now()
);
create index missing_review_entity_idx on missing_review (entity_id);
