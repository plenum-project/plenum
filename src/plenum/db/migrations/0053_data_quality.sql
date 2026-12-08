-- 0053: data quality, find and show (0.20.0; docs/data-quality.md).
--
-- Plenum looks at the samples in the analytics store for the ones that are
-- not a faithful record (missing, flatline, out of range, spike, counter
-- fault), and keeps what it finds here. Nothing in the store is changed.
--
--   quality_building   one row per building whose point data is checked: how
--                      far back Plenum looked when it started (30 days, a
--                      setting) and how far its samples have been through
--                      the checks.
--   quality_finding    one row per finding: a check, a point, a time range.
--                      `ended_at` null: it was still so at the last look.
--                      No foreign key to `point`, as `point_stream` has
--                      none: a finding outlives the point.
--   quality_point      a checked point's first sample in the store, within
--                      the look-back: before it no sample was due.
--   quality_point_day  per point and day (UTC): how many samples were due
--                      and how many arrived. Device health's delivery is
--                      read from this, not from a scan of the store.
--
-- Times of samples are `timestamp` in UTC, as in `point_stream`.
set search_path = plenum, public;

create table quality_building (
    building_id      uuid primary key references location (id) on delete cascade,
    started_at       timestamptz not null default now(),
    look_back_from   timestamp not null,   -- Plenum looked no further back by itself (UTC)
    checked_through  timestamp,            -- samples up to here have been through the checks
    last_run_at      timestamptz,
    last_error       text
);

create table quality_finding (
    id             uuid primary key default gen_random_uuid(),
    building_id    uuid not null,
    point_id       uuid not null,
    connection_id  uuid,                   -- the device the point was read from when it was found
    kind           text not null
                   check (kind in ('missing', 'flatline', 'range', 'spike', 'counter')),
    started_at     timestamp not null,     -- UTC
    ended_at       timestamp,              -- null: still so at the last look
    samples        integer not null default 0,  -- samples in it, or samples that did not arrive
    detail         jsonb not null default '{}'::jsonb,
    found_at       timestamptz not null default now(),
    updated_at     timestamptz not null default now(),
    check (ended_at is null or ended_at >= started_at)
);
create index quality_finding_building_idx on quality_finding (building_id, started_at);
create index quality_finding_point_idx on quality_finding (point_id, kind, started_at);
create index quality_finding_device_idx on quality_finding (connection_id);

create table quality_point (
    point_id     uuid primary key,
    building_id  uuid not null,
    first_ts     timestamp not null        -- UTC
);

create table quality_point_day (
    point_id   uuid not null,
    day        date not null,              -- UTC
    expected   integer not null,
    received   integer not null,
    primary key (point_id, day)
);

-- How far back Plenum looks by itself when a building is first checked.
insert into setting (key, value) values ('quality.look_back_days', '30')
on conflict (key) do nothing;
