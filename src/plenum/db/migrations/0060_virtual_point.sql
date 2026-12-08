-- 0.21.0: virtual points (docs/data-integration.md, Virtual points).
--
-- A virtual point is a point like any other: an `entity` and a `point` row,
-- on an equipment, a space, or a loop or system. What differs is where its
-- samples come from: a formula over other points, worked out in the
-- analytics store, not a device. So its `point` row has no device point
-- and no topic, and it has a row here.
--
--   virtual_point           one row a virtual point
--     formula    as it was written, in the formula language (plenum.formula),
--                naming each point it reads in [square brackets]
--     inputs     the points those names meant when it was saved, in the
--                order the formula first names them. The ids decide what is
--                read; the names are written again from them when shown, so
--                renaming an input changes nothing.
--     step_s     one value every this many seconds, on the clock
--     calculated_through   its samples are in the store up to here (UTC).
--                null: none yet, or all of it is to be worked out again
--     restart    work the whole history out again from the first sample
--                (the formula, step or unit changed and was published)
--     redo_from, redo_to   a stretch to work out again: an input was filled,
--                excluded or corrected there
--     error      why the last calculation stopped, in words; null: it did not
--   virtual_point_formula   every formula a virtual point has had, with the
--                dates it applied. Never deleted from.

create table virtual_point (
    point_id            uuid primary key references point (id) on delete cascade,
    formula             text not null,
    inputs              uuid[] not null,
    step_s              integer not null check (step_s between 1 and 86400),
    calculated_through  timestamp,
    restart             boolean not null default false,
    redo_from           timestamp,
    redo_to             timestamp,
    error               text,
    made_by             text,
    made_at             timestamptz not null default now(),
    changed_by          text,
    changed_at          timestamptz not null default now()
);
create index virtual_point_inputs_idx on virtual_point using gin (inputs);

create table virtual_point_formula (
    id        bigserial primary key,
    point_id  uuid not null,              -- no foreign key: the record outlives the point
    formula   text not null,
    inputs    uuid[] not null,
    step_s    integer not null,
    unit      text,
    from_at   timestamptz not null default now(),
    to_at     timestamptz,                -- null: the one in use
    set_by    text
);
create index virtual_point_formula_point_idx on virtual_point_formula (point_id, from_at desc);

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias',
                      'adjust', 'set_formula'));
