-- 0.29.0: history import (docs/publish.md, History import).
--
-- A building's past samples, held by another system, are sent to a landing
-- table in the analytics store (`history_landing`) and copied from there
-- into `point_data` by Plenum, a month at a time, each row under the point
-- that claims its source id (the point's historian id, as published). The
-- samples never pass through Postgres. What is kept here is who did what:
--
--   history_load    one row each time a file was loaded into the landing table
--   history_copy    one row per building and month copied into point data
--     stamp         the `sent_at` its rows carry in the store
--     landed_at     the newest arrival among the landing rows it copied: rows
--                   that arrive later make the month read as waiting again
--     cleared_at    when the building's landing rows were cleared after it
--   history_start   a point whose history is taken only from a date on,
--                   because what its source id meant changed before that date
--   history_removal one row each time a point's imported samples were taken
--                   out of point data again (it was matched to the wrong id)
set search_path = plenum, public;

create table history_load (
    id         uuid primary key default gen_random_uuid(),
    file       text not null,
    sender     text not null,            -- what the landing rows carry as `sender`
    samples    bigint not null default 0,
    sources    integer not null default 0,
    first_ts   timestamp,                -- UTC
    last_ts    timestamp,
    loaded_by  text,
    loaded_at  timestamptz not null default now()
);

create table history_copy (
    building_id  uuid not null,          -- no foreign key: the record outlives the building
    month        date not null,          -- the first day of the month (UTC)
    state        text not null default 'copying'
                 check (state in ('copying', 'copied', 'failed')),
    samples      bigint not null default 0,
    stamp        timestamptz not null,
    landed_at    timestamp,              -- UTC
    error        text,
    copied_by    text,
    copied_at    timestamptz not null default now(),
    cleared_by   text,
    cleared_at   timestamptz,
    primary key (building_id, month)
);

create table history_start (
    point_id  uuid primary key,          -- no foreign key: it outlives the point
    from_ts   timestamp not null,        -- UTC: nothing older is copied
    set_by    text,
    set_at    timestamptz not null default now()
);

create table history_removal (
    id          uuid primary key default gen_random_uuid(),
    point_id    uuid not null,           -- no foreign key: it outlives the point
    samples     bigint not null,
    removed_by  text,
    removed_at  timestamptz not null default now()
);

do $$
declare
    t text;
begin
    foreach t in array array['history_load', 'history_copy', 'history_start', 'history_removal'] loop
        execute format(
            'create trigger activity_added after insert on plenum.%I '
            'referencing new table as changed for each statement '
            'execute function plenum.activity_added()', t);
        execute format(
            'create trigger activity_removed after delete on plenum.%I '
            'referencing old table as changed for each statement '
            'execute function plenum.activity_removed()', t);
        execute format(
            'create trigger activity_changed after update on plenum.%I '
            'referencing new table as changed old table as was for each statement '
            'execute function plenum.activity_changed()', t);
    end loop;
end $$;

select watch_model('history_load');
select watch_model('history_copy');
select watch_model('history_start');
select watch_model('history_removal');
