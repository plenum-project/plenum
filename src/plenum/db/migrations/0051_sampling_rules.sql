-- 0051: sampling rules (0.19.1; docs/publish.md "What is kept", decisions 2026-12-04).
--
-- Every point is sampled at its device's rate and, until a rule says
-- otherwise, every sample is sent to the store. A rule keeps fewer of them
-- for a group of points: one every so many minutes, on the clock, or one
-- when the value changes and at least every so often (the heartbeat).
--
-- A rule names its group one of three ways:
--   all     every point. One rule, always there: the standard.
--   kind    a kind of value: number, bool, enum or string ("binary points").
--   class   a Brick class and every class under it ("energy sensors").
-- For one point the most specific rule decides: the nearest class above it
-- that has a rule, else its kind's, else the standard.
--
-- A class is kept by its name (`brick:Energy_Sensor`), not by a reference
-- into the class table: loading a newer Brick replaces that table, and a
-- rule must not vanish with a class that was renamed. A rule whose class is
-- gone is listed as such and decides nothing.
--
-- Rules shape what is sent, not what is sampled: Postgres holds every sample
-- for its window. And a rule takes effect for a building when its points
-- are next published, like every other change a person signs off: what a
-- point was published as is `point_stream.keep`.
set search_path = plenum, public;

create table sampling_rule (
    id                 uuid primary key default gen_random_uuid(),
    target             text not null check (target in ('all', 'kind', 'class')),
    class_curie        text,
    value_kind         text check (value_kind in ('number', 'bool', 'enum', 'string')),
    keep               text not null check (keep in ('every', 'interval', 'change')),
    minutes            int check (minutes between 1 and 1440),
    heartbeat_minutes  int check (heartbeat_minutes between 1 and 10080),
    set_by             text,
    set_at             timestamptz not null default now(),
    check ((target = 'class') = (class_curie is not null)),
    check ((target = 'kind') = (value_kind is not null)),
    check ((keep = 'interval') = (minutes is not null)),
    check ((keep = 'change') = (heartbeat_minutes is not null))
);
create unique index sampling_rule_all_idx on sampling_rule ((true)) where target = 'all';
create unique index sampling_rule_kind_idx on sampling_rule (value_kind) where target = 'kind';
create unique index sampling_rule_class_idx on sampling_rule (class_curie) where target = 'class';

insert into sampling_rule (target, keep, set_by) values ('all', 'every', 'plenum');

alter table point_stream
    add column keep          jsonb,      -- the rule it was published under; null: every sample
    add column last_kept_ts  timestamp,  -- the last sample of it that was sent (UTC)
    add column last_kept     jsonb;      -- that sample's value and flags, to tell a change by
