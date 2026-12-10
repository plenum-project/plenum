-- 0011_acquisition
--
-- Live data enters Plenum. Decisions of 2026-11-06 (docs/decisions.md):
-- VOLTTRON acquires, Plenum models; the stock VOLTTRON Postgres historian
-- writes into Plenum's own database; Plenum reads it through one view.
--
-- Three layers, in the order an operator meets them (the shape operators know:
-- Connectors app, then Builder):
--
--   acquisition_node  one VOLTTRON instance. Many nodes write to this one
--                     database; the node is where a device is polled from.
--   network           one BACnet stack, MS/TP trunk, REST host or Modbus
--                     bus on a node — the thing a connection is reached
--                     through.
--   connection        one device as the acquisition layer sees it: how we
--                     talk to it (protocol, address, interval). Plenum owns
--                     this row and writes the VOLTTRON device config from
--                     it; nothing on the node is hand-edited.
--   connection_point  what the device exposes: the object list a "learn"
--                     reads once. Connector-side only; not in the model.
--   equipment, point  model entities (subtypes of `entity`, like
--                     `location`). A point exists because someone bound a
--                     connection_point to an equipment or a location; the
--                     binding is the one link between the model and the
--                     wire, and the model point carries no protocol detail.
--
-- The historian's tables live in schema `volttron` in this database, in the
-- historian's own shape (topics / data), partitioned by day here so the
-- stream is a rolling window and old days are dropped, not deleted.
-- `sample` is the only thing above this layer that reads them.

set search_path = plenum, public;

-- ---------------------------------------------------------------------------
-- Classes the model needs before brick-load has run
-- ---------------------------------------------------------------------------

insert into brick_class (iri, curie, local_name, label, kind, brick_version) values
    ('https://brickschema.org/schema/Brick#Equipment', 'brick:Equipment', 'Equipment', 'Equipment', 'Equipment', '1.5.0'),
    ('https://brickschema.org/schema/Brick#Point',     'brick:Point',     'Point',     'Point',     'Point',     '1.5.0')
on conflict (iri) do nothing;

-- ---------------------------------------------------------------------------
-- Acquisition: nodes, networks, connections, learned points
-- ---------------------------------------------------------------------------

create table acquisition_node (
    id          uuid primary key default gen_random_uuid(),
    code        text not null unique check (code ~ '^[a-z0-9][a-z0-9-]*$'),
    label       text not null,
    kind        text not null default 'volttron' check (kind in ('volttron')),
    host        text,
    notes       text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);
create trigger acquisition_node_touch before update on acquisition_node
    for each row execute function touch_updated_at();

create table network (
    id              uuid primary key default gen_random_uuid(),
    node_id         uuid not null references acquisition_node (id) on delete cascade,
    kind            text not null check (kind in (
                        'bacnet-ip', 'bacnet-mstp', 'bacnet-virtual',
                        'distech-rest', 'modbus-tcp', 'modbus-rtu', 'jasper', 'other')),
    label           text not null,
    bacnet_network  integer,            -- BACnet network number
    router_address  text,               -- MS/TP and virtual nets: the IP of the router that reaches them
    local_address   text,               -- bacnet-ip: the node's address on that network
    port            integer,
    notes           text,
    created_at      timestamptz not null default now(),
    unique (node_id, label)
);
create unique index network_node_bacnet_idx on network (node_id, bacnet_network)
    where bacnet_network is not null;

create table connection (
    id              uuid primary key default gen_random_uuid(),
    node_id         uuid not null references acquisition_node (id) on delete cascade,
    network_id      uuid references network (id),
    kind            text not null check (kind in ('bacnet', 'distech-rest', 'modbus', 'jasper')),
    label           text not null,
    "group"         text,               -- the operator's folder for it (AHU, TerminalUnits ...)
    address         text not null,      -- '10.0.0.11', '1010:3', 'https://host'
    device_instance integer,            -- BACnet device object instance
    device_path     text not null unique, -- VOLTTRON device topic below devices/: campus/building/device
    interval_s      integer not null default 60 check (interval_s > 0),
    use_cov         boolean not null default false,
    driver_config   jsonb not null default '{}', -- extra driver_config keys, pushed as-is
    enabled         boolean not null default true,
    vendor          text,
    model           text,
    equipment_id    uuid references entity (id) on delete set null, -- when the device IS the equipment
    learned_at      timestamptz,
    pushed_at       timestamptz,        -- when its config was last written for the node
    notes           text,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now(),
    unique (node_id, label)
);
create unique index connection_node_address_idx
    on connection (node_id, address, coalesce(device_instance, -1));
create index connection_network_idx on connection (network_id);
create trigger connection_touch before update on connection
    for each row execute function touch_updated_at();

create table connection_point (
    id             uuid primary key default gen_random_uuid(),
    connection_id  uuid not null references connection (id) on delete cascade,
    external_id    text not null,       -- 'analog-input,1'; a REST path; a Modbus register
    name           text not null,       -- what the device calls it (object-name)
    description    text,
    kind           text check (kind in ('number', 'bool', 'enum', 'string')),
    unit           text,
    writable       boolean not null default false,
    property       text not null default 'presentValue', -- VOLTTRON/bacpypes spelling
    enum_labels    jsonb,               -- state-text / active-inactive text
    attributes     jsonb not null default '{}',
    first_seen     timestamptz not null default now(),
    last_seen      timestamptz not null default now(),
    missing_since  timestamptz,         -- a learn no longer lists it
    unique (connection_id, external_id)
);

-- ---------------------------------------------------------------------------
-- Model: equipment and points
-- ---------------------------------------------------------------------------

create table equipment (
    id          uuid primary key references entity (id) on delete cascade,
    location_id uuid references location (id)
);
create index equipment_location_idx on equipment (location_id);

create table point (
    id                  uuid primary key references entity (id) on delete cascade,
    equipment_id        uuid references equipment (id),
    location_id         uuid references location (id),
    connection_point_id uuid unique references connection_point (id) on delete set null,
    topic               text unique,    -- the historian topic once bound: device_path/point_name
    kind                text not null check (kind in ('number', 'bool', 'enum', 'string')),
    unit                text,
    writable            boolean not null default false,
    check (equipment_id is not null or location_id is not null)
);
create index point_equipment_idx on point (equipment_id);
create index point_location_idx on point (location_id);

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind'));

-- ---------------------------------------------------------------------------
-- The historian's tables: VOLTTRON's shape, Plenum's partitions
-- ---------------------------------------------------------------------------
--
-- volttron-postgresql-historian with `table_prefix: volttron` writes to
-- volttron.topics and volttron.data; its CREATE TABLE IF NOT EXISTS finds
-- these and leaves them alone. `data` is range-partitioned by day;
-- volttron_ensure_partitions() keeps days ahead created and
-- volttron_drop_partitions_before() is the retention policy. The default
-- partition catches anything outside the created range so a write never
-- fails for want of a partition.

create schema if not exists volttron;

create table if not exists volttron.topics (
    topic_id    serial primary key,
    topic_name  varchar(512) not null unique,
    metadata    text
);

create table if not exists volttron.data (
    ts           timestamp not null,
    topic_id     integer not null,
    value_string text not null,
    unique (topic_id, ts)
) partition by range (ts);

create table if not exists volttron.data_default partition of volttron.data default;

create or replace function volttron_ensure_partitions(days_ahead integer default 7)
returns integer language plpgsql as $$
declare
    d date := current_date - 1;
    n integer := 0;
    part text;
begin
    while d <= current_date + days_ahead loop
        part := 'data_' || to_char(d, 'YYYYMMDD');
        if to_regclass('volttron.' || part) is null then
            execute format(
                'create table volttron.%I partition of volttron.data for values from (%L) to (%L)',
                part, d, d + 1);
            n := n + 1;
        end if;
        d := d + 1;
    end loop;
    return n;
end $$;

create or replace function volttron_drop_partitions_before(keep_from date)
returns integer language plpgsql as $$
declare
    r record;
    n integer := 0;
begin
    for r in
        select c.relname
        from pg_inherits i
        join pg_class c on c.oid = i.inhrelid
        join pg_class p on p.oid = i.inhparent
        join pg_namespace ns on ns.oid = p.relnamespace
        where ns.nspname = 'volttron' and p.relname = 'data'
          and c.relname ~ '^data_\d{8}$'
          and to_date(substr(c.relname, 6), 'YYYYMMDD') < keep_from
    loop
        execute format('drop table volttron.%I', r.relname);
        n := n + 1;
    end loop;
    return n;
end $$;

select volttron_ensure_partitions(7);

-- ---------------------------------------------------------------------------
-- The one interface above the historian
-- ---------------------------------------------------------------------------
--
-- The historian stores every value JSON-encoded in value_string and the
-- timestamp as naive UTC. `sample` types the value and binds the row to the
-- model point by topic. Nothing else reads volttron.*; if the write path
-- ever changes, this view changes and the model does not.

create view sample as
select
    p.id                                  as point_id,
    (d.ts at time zone 'UTC')             as ts,
    case when jsonb_typeof(v.j) = 'number'  then (v.j #>> '{}')::double precision end as value_num,
    case when jsonb_typeof(v.j) = 'boolean' then (v.j #>> '{}')::boolean end          as value_bool,
    case when jsonb_typeof(v.j) = 'string'  then (v.j #>> '{}') end                   as value_text,
    d.value_string                        as raw
from volttron.data d
join volttron.topics t on t.topic_id = d.topic_id
join point p on p.topic = t.topic_name
cross join lateral (
    select case when pg_input_is_valid(d.value_string, 'jsonb')
                then d.value_string::jsonb end as j
) v;

-- Per connection: what is learned, what is bound, when it last reported.
create view connection_status as
select
    c.id,
    c.node_id,
    c.network_id,
    c.kind,
    c.label,
    c."group",
    c.address,
    c.device_instance,
    c.device_path,
    c.interval_s,
    c.enabled,
    c.equipment_id,
    c.learned_at,
    c.pushed_at,
    (select count(*) from connection_point cp
      where cp.connection_id = c.id and cp.missing_since is null) as learned_points,
    (select count(*) from point p
      join connection_point cp on cp.id = p.connection_point_id
      where cp.connection_id = c.id)                              as bound_points,
    (select max(d.ts at time zone 'UTC')
       from point p
       join connection_point cp on cp.id = p.connection_point_id
       join volttron.topics t on t.topic_name = p.topic
       join volttron.data d on d.topic_id = t.topic_id
      where cp.connection_id = c.id)                              as last_sample_at
from connection c;

-- Per node: the numbers that decide whether the write path ever changes.
create view node_status as
select
    n.id,
    n.code,
    n.label,
    n.host,
    (select count(*) from connection c where c.node_id = n.id)                     as connections,
    (select count(*) from connection c where c.node_id = n.id and c.enabled)       as enabled,
    (select count(*) from point p
       join connection_point cp on cp.id = p.connection_point_id
       join connection c on c.id = cp.connection_id
      where c.node_id = n.id)                                                       as bound_points,
    (select max(cs.last_sample_at) from connection_status cs where cs.node_id = n.id) as last_sample_at,
    (select count(*) from volttron.data d
       join volttron.topics t on t.topic_id = d.topic_id
       join point p on p.topic = t.topic_name
       join connection_point cp on cp.id = p.connection_point_id
       join connection c on c.id = cp.connection_id
      where c.node_id = n.id and d.ts >= (now() at time zone 'UTC') - interval '24 hours') as samples_24h
from acquisition_node n;
