-- 0.31.0: an MQTT source (docs/data-integration.md, MQTT sources).
--
-- A third way samples arrive. A device is read by a node. A sync source
-- sends, through a sender written for it. An MQTT source publishes to a
-- broker, and Plenum listens: `plenum mqtt run` keeps one connection to the
-- broker a source, reads each message by the source's layout, and hands the
-- values to the same intake a sync source's sender calls.
--
-- So an MQTT source is held as a sync source is (acquisition_node kind
-- 'sync', its groups as connections, its values as connection_points) and
-- everything built on those works unchanged: the tree on Data integration,
-- binding, publishing, the stream. What is new is here:
--
--   mqtt_source  what a person says about the broker and its messages.
--   mqtt_status  what the listener last saw. One row a source.

set search_path = plenum, public;

create table mqtt_source (
    node_id        uuid primary key references acquisition_node (id) on delete cascade,
    host           text not null,
    port           integer not null check (port between 1 and 65535),
    tls            boolean not null default true,
    ca_file        text,              -- a broker with a private certificate: its CA, a file on the host
    credential_id  uuid references credential (id),
    client_id      text not null unique,  -- a broker keeps one connection a client id
    topics         text[] not null check (cardinality(topics) between 1 and 20),
    layout         jsonb not null,    -- how a message is read (ops/mqtt.py, Layout)
    discover       boolean not null default true,  -- list devices and values as they are first seen
    enabled        boolean not null default true
);

create table mqtt_status (
    node_id        uuid primary key references acquisition_node (id) on delete cascade,
    heard_at       timestamptz not null default now(),  -- the listener's last report
    connected      boolean not null default false,
    since          timestamptz,       -- connected, or not, since
    last_error     text,
    last_message_at timestamptz,
    messages       bigint not null default 0,
    unreadable     bigint not null default 0,  -- messages the layout could not read
    unbound        bigint not null default 0,  -- values of points nobody bound
    last_unreadable text,
    -- the topics the listener last subscribed to under the source's client
    -- name: a broker remembers them, so one taken away has to be unsubscribed
    subscribed     text[] not null default '{}'
);

-- A person's setup: kept for Activity (0064).
create trigger activity_added after insert on plenum.mqtt_source
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.mqtt_source
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.mqtt_source
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();

-- How often a group of an MQTT source is expected to be heard from uses the
-- sync kind's profiles; a sensor that reports on its own schedule needs a
-- longer one than a sender that is asked.
insert into tuning_profile (kind, name, interval_s, notes) values
    ('sync', '6 hours', 21600, 'Heard from at least every six hours.')
on conflict (kind, name) do nothing;
