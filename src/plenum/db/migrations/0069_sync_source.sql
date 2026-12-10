-- 0069_sync_source
--
-- A second kind of data source (0.30.0; docs/data-integration.md, Sync
-- sources). Until now every sample was read from a device by a node and
-- stamped by Plenum when it was read. A sync source is a system that already
-- holds the samples with their own times: another historian, a broker, a
-- feed. It sends Plenum its point list and, for the points a person bound,
-- the samples that are newer than what Plenum has.
--
-- It is held in the tables the devices are held in, so that everything built
-- on them (learned points, binding, the Data integration page, publishing,
-- streaming) works for it unchanged:
--
--   acquisition_node  kind 'sync': the system that sends. It signs in with a
--                     node token, like a VOLTTRON node.
--   connection        kind 'sync': one group of its points, as the sender
--                     names it (a site, a folder). Made when the list arrives.
--   connection_point  its points. A person binds them like learned points.
--
-- The samples go where a node's historian writes (volttron.topics / data),
-- so `sample` and everything above it read them like any other.

set search_path = plenum, public;

alter table acquisition_node drop constraint acquisition_node_kind_check;
alter table acquisition_node
    add constraint acquisition_node_kind_check check (kind in ('volttron', 'sync'));

alter table connection drop constraint connection_kind_check;
alter table connection
    add constraint connection_kind_check
    check (kind in ('bacnet', 'distech-rest', 'modbus', 'jasper', 'sync'));

alter table tuning_profile drop constraint tuning_profile_kind_check;
alter table tuning_profile
    add constraint tuning_profile_kind_check
    check (kind in ('bacnet', 'distech-rest', 'modbus', 'jasper', 'sync'));

-- For a sync source the interval is how often the sender is asked to send.
insert into tuning_profile (kind, name, interval_s, notes) values
    ('sync', '15 min', 900,   'The sender is asked to send what is new every 15 minutes.'),
    ('sync', '1 hour', 3600,  'The sender is asked to send what is new every hour.'),
    ('sync', '1 day',  86400, 'The sender is asked to send what is new once a day.')
on conflict (kind, name) do nothing;

-- How far each point has been received: the time of its newest sample that
-- Plenum took. The sender asks for these and sends what is newer, so it
-- keeps no state of its own. Kept here and not read off the samples, which
-- Postgres deletes after a few days.
create table sync_mark (
    connection_point_id uuid primary key references connection_point (id) on delete cascade,
    received_through    timestamp not null,      -- UTC, like volttron.data.ts
    samples             bigint not null default 0,
    received_at         timestamptz not null default now()
);

-- What the sender last said and did. One row a source.
create table sync_contact (
    node_id       uuid primary key references acquisition_node (id) on delete cascade,
    seen_at       timestamptz not null default now(),  -- its last call of any kind
    sender        text,              -- what it says it is: a name and a version
    points_at     timestamptz,       -- when its last whole point list ended
    points        integer,           -- how many points that list had
    samples_at    timestamptz,       -- when it last sent samples
    samples       bigint not null default 0,           -- samples taken, in all
    refused       bigint not null default 0,           -- samples not taken, in all
    last_refusal  text               -- why the last ones were not taken
);

-- The ids of a point list that is still arriving, a part at a time. When the
-- last part is in, a point of the source that is not here is marked missing.
create table sync_list (
    node_id        uuid not null references acquisition_node (id) on delete cascade,
    run            text not null,
    connection_id  uuid not null references connection (id) on delete cascade,
    external_id    text not null,
    primary key (node_id, run, connection_id, external_id)
);

-- A day's partition for samples that arrive with a time in the past. A node's
-- samples are always of today, and `volttron_ensure_partitions` makes those
-- days ahead of time. A sync source sends days that may have no partition
-- yet; a row in the default partition would never be dropped with its day.
create or replace function volttron_ensure_day(d date)
returns boolean language plpgsql as $$
declare
    part text := 'data_' || to_char(d, 'YYYYMMDD');
begin
    if to_regclass('volttron.' || part) is not null then
        return false;
    end if;
    begin
        execute format(
            'create table volttron.%I partition of volttron.data for values from (%L) to (%L)',
            part, d, d + 1);
    exception when others then
        return false;  -- the default partition holds rows of that day: they stay there
    end;
    return true;
end $$;
