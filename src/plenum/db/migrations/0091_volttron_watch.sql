-- 0.48.2: is VOLTTRON itself keeping up (docs/diagnostics.md, "VOLTTRON nodes").
--
-- Until now Plenum saw only what follows from trouble on a node: a device
-- that went quiet, a building behind. These tables hold what the node's
-- VOLTTRON is doing. All of it is written by Plenum itself or by a node;
-- nothing here is the model and nothing is published.
--
--   device_poll    when each polled device's last round of readings came.
--                  A device silent for an hour is not counted as due: that
--                  is Device health's to show, not VOLTTRON running late.
--   node_watch     how far a node's readings have been counted, and since
--                  when it has been stalled (its driver runs and nothing
--                  comes), if it is.
--   node_service   each VOLTTRON process a node reported: the platform, its
--                  agents, the driver's protocol proxies.
--     process      which process it was (its id and start on the node):
--                  another value is a restart
--     missing_since  set while a process the node had is not running
--   node_event     each restart and stall. Kept 90 days.
--     by_plenum    plenum-node-sync restarted it to store new settings

create table device_poll (
    connection_id  uuid primary key references connection (id) on delete cascade,
    last_at        timestamptz not null
);

create table node_watch (
    node_id          uuid primary key references acquisition_node (id) on delete cascade,
    counted_through  timestamptz,
    stalled_since    timestamptz
);

create table node_service (
    node_id        uuid not null references acquisition_node (id) on delete cascade,
    name           text not null,
    process        text not null,
    started_at     timestamptz not null,
    seen_at        timestamptz not null,
    missing_since  timestamptz,
    primary key (node_id, name)
);

create table node_event (
    id         bigserial primary key,
    node_id    uuid not null references acquisition_node (id) on delete cascade,
    service    text not null,
    kind       text not null check (kind in ('restart', 'stall')),
    at         timestamptz not null,
    by_plenum  boolean not null default false
);
create index node_event_node_idx on node_event (node_id, at desc);
