-- 0007_operator_edits
--
-- The operator edits the tree (decisions 2026-11-04). Four things follow:
--
--   origin       every entity says where it came from: `source` (a load),
--                `operator` (added by hand, no source has it) or
--                `operator-removed` (deleted by hand: hidden, kept, so a
--                reload that still lists it leaves it alone instead of
--                proposing it back every time). Three states, not a flag,
--                because the removed case is the one a flag cannot express.
--   name_origin  the display name is the source's or the operator's. A
--   parent_origin  rename or a move sets the origin to `operator`; a reload
--                then keeps the operator's value and raises a proposal when
--                the source disagrees, rather than overwriting it.
--   identifier.source_name / source_parent_external_id
--                what the source last called it and where the source last
--                put it, per source. The source's view stays beside the
--                operator's; "named by operator; Archibus says PN" is a
--                join, not a guess.
--   operator_edit  the audit trail: one row per edit, before and after.
--
-- The source identifier is never renamed: a wrong code is a source
-- problem, fixed at the source.

set search_path = plenum, public;

insert into source_system (code, label, kind) values ('operator', 'Operator', 'manual')
on conflict (code) do nothing;

alter table entity
    add column origin      text not null default 'source'
                           check (origin in ('source', 'operator', 'operator-removed')),
    add column name_origin text not null default 'source'
                           check (name_origin in ('source', 'operator'));

alter table location
    add column parent_origin text not null default 'source'
                             check (parent_origin in ('source', 'operator'));

alter table identifier
    add column source_name               text,
    add column source_parent_external_id text;

create table operator_edit (
    id          bigserial primary key,
    entity_id   uuid not null references entity (id) on delete cascade,
    action      text not null check (action in ('rename', 'move', 'create', 'remove', 'restore')),
    before      jsonb,
    after       jsonb,
    edited_by   text,
    note        text,
    created_at  timestamptz not null default now()
);
create index operator_edit_entity_idx on operator_edit (entity_id, id);

-- A removed location is out of the tree: its subtree goes with it. The
-- ancestor closure is unchanged (containment is still a fact); readers that
-- show the tree filter on `origin`.
create view location_visible as
select l.id, l.parent_id, l.space_type, l.parent_origin
from location l join entity e on e.id = l.id
where e.origin <> 'operator-removed'
  and not exists (
      select 1 from location_ancestor la join entity a on a.id = la.ancestor_id
      where la.location_id = l.id and a.origin = 'operator-removed');
