-- 0.41.0: Bring in past data (docs/data-integration.md, Bring in past data).
--
-- Until now the years a source holds from before Plenum reached Plenum only
-- when somebody ran the sender by hand on the source's side, for a span of
-- dates, and then asked Plenum to copy what had landed. Now a person asks
-- on the sync source, and the two do the rest between them:
--
--   history_request        a person's ask: one site of a source (a group of
--                          its points), back to a month.
--   history_request_month  the work, a month at a time, newest first. The
--                          sender is handed a month at its next call, writes
--                          it to the landing table in the store and says so;
--                          Plenum then copies that month to the points that
--                          claim the rows (ops/history.py, as before).
--   history_sent           how far back each of the source's points has been
--                          sent, so that a later ask sends only what is new:
--                          points bound since, or months further back.
--
-- Nothing here changes how a row finds its point: a published point claims a
-- source id by its historian id, which binding a sync source's point fills in.

set search_path = plenum, public;

create table history_request (
    id             uuid primary key default gen_random_uuid(),
    node_id        uuid not null references acquisition_node (id) on delete cascade,
    connection_id  uuid not null references connection (id) on delete cascade,
    since          date not null,                 -- the first month wanted
    until          date not null,                 -- the last: the month it was asked in
    again          boolean not null default false, -- send what was sent before, too
    state          text not null default 'open'
                   check (state in ('open', 'done', 'stopped', 'cancelled')),
    error          text,                          -- why it stopped
    asked_by       text,
    asked_at       timestamptz not null default now(),
    ended_at       timestamptz,
    check (since <= until)
);
create index history_request_node on history_request (node_id, asked_at);
-- one ask at a time for a site
create unique index history_request_open on history_request (connection_id) where state = 'open';

create table history_request_month (
    request_id  uuid not null references history_request (id) on delete cascade,
    month       date not null,
    -- waiting (for the sender) | sending | sent (waiting for the copy) | copied |
    -- skipped (nothing to send) | failed
    state       text not null default 'waiting'
                check (state in ('waiting', 'sending', 'sent', 'copied', 'skipped', 'failed')),
    points      integer,       -- the points the sender was handed
    handed      uuid[],        -- which (connection_point), until the month is copied
    sent_rows   bigint,        -- rows the sender says it wrote to the landing table
    samples     bigint,        -- samples the copy added to point data
    note        text,          -- what a person should know: left out, not at the source
    error       text,
    handed_at   timestamptz,
    sent_at     timestamptz,
    copied_at   timestamptz,
    primary key (request_id, month)
);

create table history_sent (
    connection_point_id  uuid primary key references connection_point (id) on delete cascade,
    sent_from            date not null,    -- every month from this one on has been sent
    sent_at              timestamptz not null default now()
);

-- A person's ask is kept for Activity; the months and marks are Plenum's and
-- the sender's own bookkeeping (ops/activity.py NOT_KEPT).
create trigger activity_added after insert on plenum.history_request
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.history_request
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.history_request
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
