-- 0.34.0: a Haystack source (docs/data-integration.md, Haystack sources).
--
-- A fourth way samples arrive. A device is read by a node. A sync source
-- sends. An MQTT source publishes and Plenum listens. A Haystack source is a
-- server that already keeps history (a building controller with a Haystack
-- service, another historian) and answers the open Haystack protocol: Plenum
-- signs in to it and reads, on a pace of its own, the stored history of the
-- points a person bound. It never subscribes to live values and never writes.
--
-- So a Haystack source is held as a sync source is (acquisition_node kind
-- 'sync', its groups as connections, its points as connection_points, its
-- marks in sync_mark) and everything built on those works unchanged: the
-- tree on Data integration, binding, publishing, the stream. What is new:
--
--   haystack_source  what a person says about the server and the pace.
--   haystack_status  what the reader last saw. One row a source.
--   haystack_cursor  how far each bound point's history has been asked for.

set search_path = plenum, public;

create table haystack_source (
    node_id        uuid primary key references acquisition_node (id) on delete cascade,
    uri            text not null,     -- where its operations are: https://host/haystack
    sign_in        text not null default 'auto'
                   check (sign_in in ('auto', 'haystack', 'station', 'basic')),
    credential_id  uuid references credential (id),
    ca_file        text,              -- a private certificate: its authority, a file on the host
    learn_filter   text not null default 'point and his',  -- which records Learn lists
    group_tag      text not null default 'siteRef',  -- the tag that says what a point belongs to
    every_s        integer not null default 900 check (every_s between 60 and 86400),
    pause_ms       integer not null default 250 check (pause_ms between 0 and 60000),
    enabled        boolean not null default true
);

create table haystack_status (
    node_id        uuid primary key references acquisition_node (id) on delete cascade,
    heard_at       timestamptz not null default now(),  -- the reader's last report
    connected      boolean not null default false,
    since          timestamptz,       -- connected, or not, since
    last_error     text,
    signed_in_as   text,              -- the sign-in that worked
    server         text,              -- what the server says it is: a product and a version
    cycle_at       timestamptz,       -- when the last round over the bound points ended
    cycle_s        real,              -- how long it took
    cycle_points   integer,           -- how many points it read
    behind         integer not null default 0,  -- bound points still catching up
    requests       bigint not null default 0,   -- history reads, in all
    failed         bigint not null default 0,   -- of them, not answered
    pause_ms       integer,           -- the pause in use: longer when the server is slow
    learning       boolean not null default false,
    learn_error    text
);

-- A point's history is asked for a day at a time. `sync_mark` says how far
-- samples have been taken; this says how far they have been asked for, which
-- is further when a day held nothing (the source was off, the point is new).
create table haystack_cursor (
    connection_point_id uuid primary key references connection_point (id) on delete cascade,
    asked_through       timestamp not null,     -- UTC, like sync_mark.received_through
    asked_at            timestamptz not null default now(),
    last_error          text
);

-- A person's setup: kept for Activity (0064).
create trigger activity_added after insert on plenum.haystack_source
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.haystack_source
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.haystack_source
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
