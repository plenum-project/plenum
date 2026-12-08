-- 0.24.0: Diagnostics (docs/diagnostics.md).
--
-- How the install is keeping up as it grows: each machine, the two stores,
-- the scheduled work and the web app's own pages, kept so that a trend
-- shows. Nothing here is the model and nothing is published.
--
--   diag_sample   a figure a minute: a machine's processor, memory and
--                 disks, a store's size, the model's size, freshness.
--                 Written by plenum-web. Kept 30 days.
--     machine     'host' (the Plenum host), 'node:<code>', 'store' (the
--                 analytics store's host), 'postgres', 'plenum' (figures
--                 that are of no machine)
--     key         what is measured: 'cpu', 'mem', 'disk:/', 'points', ...
--   diag_week     the same figures, one row a week (the week's Monday),
--                 added to as each minute's figure is written: the mean is
--                 total / n. Kept for good; this is the long-term view.
--   job_run       one row each time scheduled work ends: the send to the
--                 store, the data quality checks, the virtual points, the
--                 daily maintenance, a person's publish. Kept 90 days.
--     amount, unit  how much it handled ('samples', 'points', 'rows')
--   page_time     how long the web app's routes took, counted an hour and
--                 a route at a time in fixed buckets of milliseconds
--                 (plenum.ops.diagnostics.PAGE_BUCKETS). Kept 30 days.
--   node_report   what each node last said about its own machine and the
--                 Plenum packages installed on it (plenum-node-sync,
--                 0.24.0). One row a node.

create table diag_sample (
    machine  text not null,
    key      text not null,
    at       timestamptz not null,
    value    double precision not null,
    primary key (machine, key, at)
);
create index diag_sample_at_idx on diag_sample (at);

create table diag_week (
    machine  text not null,
    key      text not null,
    week     date not null,
    total    double precision not null,
    n        integer not null,
    highest  double precision not null,
    primary key (machine, key, week)
);

create table job_run (
    id          bigserial primary key,
    job         text not null,
    scope       text,
    started_at  timestamptz not null,
    seconds     double precision not null,
    amount      bigint,
    unit        text,
    error       text
);
create index job_run_job_idx on job_run (job, started_at desc);

create table page_time (
    hour     timestamptz not null,
    route    text not null,
    n        integer not null,
    total_ms double precision not null,
    buckets  integer[] not null,
    primary key (hour, route)
);

create table node_report (
    node_id      uuid primary key references acquisition_node (id) on delete cascade,
    reported_at  timestamptz not null default now(),
    version      text,
    figures      jsonb not null default '{}'::jsonb
);
