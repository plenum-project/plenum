-- 0.32.0: Plenum's own MQTT broker (docs/data-integration.md, Plenum's broker).
--
-- A site with no broker gets one from Plenum: a standard Mosquitto that
-- Plenum starts, writes the settings of, and stops. Devices publish to it
-- under a login each; Plenum listens to it as to any broker, through an
-- MQTT source.
--
--   mqtt_broker         the one broker's settings. One row.
--   mqtt_broker_login   a device's login: a name, the hash of its password
--                       (the password itself is shown once and not kept)
--                       and the topics it may publish to.
--   mqtt_broker_status  what the part of Plenum that runs the broker last
--                       saw. One row.

set search_path = plenum, public;

create table mqtt_broker (
    id          boolean primary key default true check (id),
    name        text not null default 'broker',
    enabled     boolean not null default false,
    port        integer not null default 1883 check (port between 1 and 65535),
    -- Plenum's own listener reads over the host's loopback, on a port of its own
    local_port  integer not null default 1884 check (local_port between 1 and 65535),
    cert_file   text,   -- with both, devices connect encrypted (TLS)
    key_file    text,
    check (port <> local_port),
    check ((cert_file is null) = (key_file is null))
);
insert into mqtt_broker default values;

create table mqtt_broker_login (
    id            uuid primary key default gen_random_uuid(),
    name          text not null unique check (name ~ '^[a-z0-9][a-z0-9_.-]{0,62}$'),
    password_hash text not null,
    topics        text[] not null check (cardinality(topics) between 1 and 20),
    enabled       boolean not null default true,
    note          text,
    created_at    timestamptz not null default now(),
    created_by    text
);

create table mqtt_broker_status (
    id        boolean primary key default true check (id),
    heard_at  timestamptz not null default now(),
    running   boolean not null default false,
    since     timestamptz,
    error     text,
    version   text,
    -- by login name: {connected, clients, address, at}
    clients   jsonb not null default '{}'
);

-- A person's setup: kept for Activity (0064). The broker's one row is only
-- ever changed, but a kept table carries all three.
create trigger activity_added after insert on plenum.mqtt_broker
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.mqtt_broker
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.mqtt_broker
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
create trigger activity_added after insert on plenum.mqtt_broker_login
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.mqtt_broker_login
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.mqtt_broker_login
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
