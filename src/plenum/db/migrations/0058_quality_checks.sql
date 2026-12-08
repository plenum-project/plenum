-- 0058: data quality, custom checks (0.20.6; docs/data-quality.md, What
-- Plenum misses).
--
-- The five checks are for what is wrong with any building's data. A saved
-- custom check is an owner's own: a name, a group of points and a condition
-- written in the formula language (plenum.formula). It runs with the five
-- and files findings the same way.
--
--   quality_check   one row per saved check. Its group is a sensitivity
--                   rule's: a kind of value, a Brick class with its
--                   subclasses (in one unit, or any), or one point.
--     condition     the formula, as Plenum writes it back
--     for_s         the condition must hold this long to be a finding;
--                   0: any one sample is
--     off           kept, and finds nothing
--
-- A finding of a custom check has kind `custom` and the check's id. No
-- foreign key: what a check found stays when the check is removed, and
-- its name is kept in the finding's detail.
set search_path = plenum, public;

create table quality_check (
    id           uuid primary key default gen_random_uuid(),
    name         text not null check (length(name) between 1 and 80),
    target       text not null check (target in ('kind', 'class', 'point')),
    class_curie  text,
    value_kind   text check (value_kind in ('number', 'bool')),
    point_id     uuid,
    unit         text,
    condition    text not null,
    for_s        integer not null default 0 check (for_s between 0 and 604800),
    off          boolean not null default false,
    set_by       text,
    set_at       timestamptz not null default now(),
    check ((target = 'class') = (class_curie is not null)),
    check ((target = 'kind') = (value_kind is not null)),
    check ((target = 'point') = (point_id is not null)),
    check (target <> 'point' or unit is null)
);
create unique index quality_check_name_idx on quality_check (lower(name));

alter table quality_finding drop constraint quality_finding_kind_check;
alter table quality_finding add constraint quality_finding_kind_check
    check (kind in ('missing', 'flatline', 'range', 'spike', 'counter', 'custom'));
alter table quality_finding add column check_id uuid;
alter table quality_finding add constraint quality_finding_custom_check
    check ((kind = 'custom') = (check_id is not null));
