-- 0.10.0: where the boxes of a diagram were put (decisions 2026-11-10).
--
-- The line diagram is generated from the model. From 0.10.0 a box can be
-- moved and stays where it was put. That is the drawing, not the model:
-- nothing here says what feeds what, and deleting every row loses only an
-- arrangement.
--
-- `view` names one picture — a workflow, the building it is narrowed to, the
-- loop it shows — because the same equipment sits differently in each.
-- `node` is what was placed: an equipment's id, or the id of a block of
-- terminal units, which is not an entity; so it is text, with no foreign
-- key, and a row left behind by something since removed is ignored.
set search_path = plenum, public;

create table diagram_position (
    view       text not null,
    node       text not null,
    x          double precision not null,
    y          double precision not null,
    updated_by text,
    updated_at timestamptz not null default now(),
    primary key (view, node)
);
