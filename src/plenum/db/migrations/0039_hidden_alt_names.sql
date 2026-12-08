-- 0039_hidden_alt_names
--
-- Two things an owner with a long building list needs (decisions 2026-11-15).
--
--   location.hidden   A building can be hidden: it stays in the model, keeps
--                     everything under it and is published like any other,
--                     but the screens and the pickers leave it out until it
--                     is shown. A portfolio is loaded whole (every building
--                     the owner has) and worked a few buildings at a time;
--                     hidden is what keeps the other five hundred out of the
--                     way. It is not `operator-removed`: a removed location
--                     is out of the model, a hidden one is only out of view.
--                     Only a building carries the flag. What is under a
--                     hidden building is hidden with it, and a site whose
--                     buildings are all hidden is hidden too — both derived
--                     (`location_hidden`), never stored, so showing one
--                     building brings its site back.
--
--   alt_name          The other names a building goes by: a construction
--                     name, an abbreviation, what it was called before it
--                     was renamed. The display name stays one name; these
--                     are matched wherever a building is given by name and
--                     are exported as skos:altLabel. The table is not
--                     `alias`, which is the learned dictionary (0006: what a
--                     source's word means); the screens call these "Alias".

set search_path = plenum, public;

alter table location
    add column hidden boolean not null default false;

create table alt_name (
    entity_id  uuid not null references entity (id) on delete cascade,
    name       text not null check (btrim(name) <> ''),
    created_by text,
    created_at timestamptz not null default now(),
    primary key (entity_id, name)
);
-- one building does not carry the same alias twice in two spellings of case
create unique index alt_name_entity_lower_idx on alt_name (entity_id, lower(name));
create index alt_name_lower_idx on alt_name (lower(name));

-- Is this location out of view? Its own flag, a hidden building above it, or
-- (a location above the buildings: a site) every building under it hidden.
-- A site with no building yet is not hidden: it was just made.
--
-- Walks up from the one location and down only as far as the first
-- buildings, so it stays cheap on a portfolio of any size (the
-- `location_ancestor` view walks every location).
create function location_hidden(loc uuid) returns boolean
language sql stable
set search_path = plenum, public
as $$
    with recursive
    building_class as (
        select iri from brick_class where curie = 'rec:Building'
        union
        select s.class_iri from brick_subclass s join building_class b on s.parent_iri = b.iri
    ),
    up as (
        select l.id, l.parent_id, l.hidden from location l where l.id = loc
        union all
        select p.id, p.parent_id, p.hidden from up u join location p on p.id = u.parent_id
    ),
    down as (
        -- the buildings under `loc`, not looking inside a building
        select l.id, e.brick_class in (select iri from building_class) as is_building, l.hidden
        from location l join entity e on e.id = l.id
        where l.parent_id = loc and e.origin <> 'operator-removed'
        union all
        select l.id, e.brick_class in (select iri from building_class), l.hidden
        from down d
        join location l on l.parent_id = d.id
        join entity e on e.id = l.id
        where not d.is_building and e.origin <> 'operator-removed'
    )
    select exists (select 1 from up where hidden)
        or (
            not exists (
                select 1 from entity e
                where e.id = loc and e.brick_class in (select iri from building_class)
            )
            and exists (select 1 from down where is_building)
            and not exists (select 1 from down where is_building and not hidden)
        )
$$;

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias'));
