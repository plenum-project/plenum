-- 0.22.1: virtual point templates (docs/data-integration.md, Templates).
--
-- A template is a virtual point written once for a kind of equipment and
-- made on every equipment of that kind. Each point it makes is an ordinary
-- virtual point (0060) that records which template made it; nothing about
-- the calculation or the store changes.
--
--   virtual_template        one row a template. It is of no building.
--     name             to find it by; no two of a name, in any case
--     equipment_class  the equipment it is for; classes under it are taken in
--     point_class, point_name, unit   the point it makes
--     step_s           one value every this many seconds; null: each point
--                      takes the longest interval among its own inputs
--     formula          as written. A [name] is read on each equipment: a
--                      point of it with that name, else its one point of
--                      that Brick class or of a class under it
--   virtual_point.template_id   the template that made the point; null for
--                      one written by hand or detached. A point with a
--                      template is changed only through the template.

create table virtual_template (
    id               uuid primary key default gen_random_uuid(),
    name             text not null,
    equipment_class  text not null references brick_class (iri),
    point_class      text not null references brick_class (iri),
    point_name       text not null,
    unit             text,
    step_s           integer check (step_s between 1 and 86400),
    formula          text not null,
    made_by          text,
    made_at          timestamptz not null default now(),
    changed_by       text,
    changed_at       timestamptz not null default now()
);
create unique index virtual_template_name_idx on virtual_template (lower(name));

alter table virtual_point
    add column template_id uuid references virtual_template (id) on delete set null;
create index virtual_point_template_idx on virtual_point (template_id)
    where template_id is not null;
