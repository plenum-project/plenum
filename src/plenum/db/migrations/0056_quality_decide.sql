-- 0056: data quality, decide (0.20.3; docs/data-quality.md, What happens to
-- a finding, and Sensitivity).
--
-- A person says what happens to a finding. Plenum records it and changes
-- nothing in the store:
--
--   source    fix at the source. The finding stays listed while it is going
--             on and closes when the data comes back good.
--   exclude   the data is wrong and is not to be estimated. Recorded here;
--             the mark on the samples in the store comes with the release
--             that first writes to the store (fills).
--   dismiss   not a problem: the reading is real.
--   (null)    nobody has said.
--
-- A sensitivity rule changes what a check takes for a finding, for a group
-- of points: a kind of value, a Brick class and every class under it (in
-- one unit, or whatever the unit), or one point. The most specific decides,
-- as with sampling rules; what a rule does not say stays as the less
-- specific had it. `off` turns the check off for the group. A class is
-- kept by its name, as in `sampling_rule`.
--
-- A counter that rolls over (999.9, then 0, on a drive that counts to
-- 1,000) is the device's counter, not a fault. The checks now know one
-- when they see it and keep where it rolls over (`quality_point`). The
-- "ran backwards" findings inside each building's look-back are taken away
-- and the window gone through again: a real step back is found again.
set search_path = plenum, public;

alter table quality_finding
    add column outcome     text check (outcome in ('source', 'exclude', 'dismiss')),
    add column decided_by  text,
    add column decided_at  timestamptz,
    add column note        text;

create table quality_rule (
    id           uuid primary key default gen_random_uuid(),
    target       text not null check (target in ('kind', 'class', 'point')),
    class_curie  text,
    value_kind   text check (value_kind in ('number', 'bool', 'enum', 'string')),
    point_id     uuid,
    unit         text,                 -- a class or kind rule for points in this unit only
    kind         text not null         -- the check
                 check (kind in ('missing', 'flatline', 'range', 'spike', 'counter')),
    off          boolean not null default false,
    low          double precision,     -- range
    high         double precision,     -- range
    size         double precision check (size > 0),          -- spike: a jump of more than this
    hours        double precision check (hours > 0),         -- flatline: the same value this long
    zero_ok      boolean,              -- flatline: a flat zero is equipment that is off
    intervals    integer check (intervals between 2 and 1000),  -- missing: this many in a row
    set_by       text,
    set_at       timestamptz not null default now(),
    check ((target = 'class') = (class_curie is not null)),
    check ((target = 'kind') = (value_kind is not null)),
    check ((target = 'point') = (point_id is not null)),
    check (target <> 'point' or unit is null)
);
create unique index quality_rule_group_idx on quality_rule
    (kind, target, coalesce(class_curie, ''), coalesce(value_kind, ''),
     coalesce(point_id::text, ''), coalesce(unit, ''));

alter table quality_point add column rolls_over_at double precision;

delete from quality_finding f using quality_building b
where b.building_id = f.building_id and f.kind = 'counter'
  and f.detail ->> 'how' = 'backwards' and f.started_at >= b.look_back_from;
update quality_building set checked_through = null;
