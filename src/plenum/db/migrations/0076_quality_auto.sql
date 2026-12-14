-- 0.33.0: automatic cleaning. Plenum may commit its own suggested fill on a
-- small finding, by a fixed rule an owner turns on (docs/data-quality.md,
-- Automatic cleaning). Nothing is on after this migration.
set search_path = plenum, public;

-- The one row of switches and limits.
create table quality_auto (
    one                boolean primary key default true check (one),
    is_on              boolean not null default false,   -- the master switch
    missing            boolean not null default false,   -- one switch a kind of finding
    spike              boolean not null default false,
    range              boolean not null default false,
    counter            boolean not null default false,
    established_days   integer not null default 30 check (established_days between 1 and 3650),
    long_days          integer not null default 90 check (long_days between 1 and 3650),
    short_minutes      integer not null default 15 check (short_minutes between 1 and 120),
    long_minutes       integer not null default 60 check (long_minutes between 1 and 120),
    per_day            integer not null default 3 check (per_day between 1 and 100),
    set_by             text,
    set_at             timestamptz,
    check (long_days >= established_days),
    check (long_minutes >= short_minutes)
);
insert into quality_auto default values;

-- Which points are critical: never changed by Plenum itself, and listed
-- first. A line is a point class (and every class under it), what the point
-- is on (a class of equipment, meter, loop or system, and every class under
-- it), or both; or one point, which may also be said not to be critical.
create table quality_critical (
    id           uuid primary key default gen_random_uuid(),
    class_curie  text,
    on_curie     text,
    point_id     uuid,
    critical     boolean not null default true,
    origin       text not null default 'owner' check (origin in ('plenum', 'owner')),
    set_by       text,
    set_at       timestamptz not null default now(),
    check (point_id is null or (class_curie is null and on_curie is null)),
    check (point_id is not null or class_curie is not null or on_curie is not null),
    check (critical or point_id is not null)
);
create unique index quality_critical_idx on quality_critical
    (coalesce(class_curie, ''), coalesce(on_curie, ''), coalesce(point_id::text, ''));

insert into quality_critical (class_curie, on_curie, origin) values
    (null, 'brick:Meter', 'plenum'),
    ('brick:Water_Temperature_Sensor', null, 'plenum'),
    ('brick:Water_Flow_Sensor', null, 'plenum'),
    ('brick:Power_Sensor', 'brick:Chiller', 'plenum'),
    ('brick:Power_Sensor', 'brick:Boiler', 'plenum'),
    ('brick:Power_Sensor', 'brick:Cooling_Tower', 'plenum'),
    ('brick:Power_Sensor', 'brick:Pump', 'plenum'),
    ('brick:Supply_Air_Temperature_Sensor', 'brick:AHU', 'plenum'),
    ('brick:Supply_Air_Static_Pressure_Sensor', 'brick:AHU', 'plenum');

-- Since when a point has been what it is now: its samples mean the same
-- (the published setup) from here. Written by the data quality job.
create table quality_trust (
    point_id    uuid primary key,
    setup_hash  text not null,
    since       timestamp not null       -- UTC
);

-- A correction Plenum made itself carries the rule that allowed it.
alter table quality_correction add column auto jsonb;

create trigger activity_added after insert on plenum.quality_critical
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.quality_critical
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.quality_critical
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
create trigger activity_changed after update on plenum.quality_auto
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
create trigger activity_added after insert on plenum.quality_auto
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.quality_auto
    referencing old table as changed for each statement
    execute function plenum.activity_removed();

-- owner's settings, changed rarely: watched like the other rule tables.
-- quality_trust is written by the data quality job and is not.
select watch_model('quality_critical');
select watch_model('quality_auto');
