-- 0.28.2: a number that moves whenever the model does.
--
-- Home and Publish work out, for every building, whether what was published
-- still matches the model: they rebuild each published area and compare.
-- That is seconds on a few hundred buildings, and it was done on every
-- load although the model rarely changes between two loads.
--
-- `model_change` holds a count that goes up once for every transaction that
-- writes to a table of the model. A reader keeps what it worked out together
-- with the count it read first, and works it out again only when the count
-- has moved (`plenum.ops.model_stamp`).
--
-- One row per database connection (its process id), so that two people
-- saving at once never wait on each other. A count becomes visible with the
-- commit that made it, and a change that is rolled back takes its count
-- with it, so the number a reader sees always belongs to the data it sees.
--
-- Every table of the schema is watched, except the ones Plenum, a job or a
-- node writes all the time and no published area reads
-- (`model_stamp.NOT_WATCHED`). A table that is watched without need only
-- costs a recount; a table left out by mistake would show a stale answer,
-- so the default is to watch. A later migration that adds a table gives it
-- the two triggers with `select watch_model('the_table')` or names it in
-- NOT_WATCHED; a test holds every table to one or the other.

create table model_change (
    pid integer primary key,
    n   bigint not null
);

create function model_changed() returns trigger language plpgsql as $$
begin
    -- once for a transaction: the setting ends with it, and with a
    -- savepoint that is rolled back, as the row does
    if current_setting('plenum.model_changed', true) is distinct from txid_current()::text then
        insert into plenum.model_change (pid, n) values (pg_backend_pid(), 1)
            on conflict (pid) do update set n = plenum.model_change.n + 1;
        perform set_config('plenum.model_changed', txid_current()::text, true);
    end if;
    return null;
end $$;

create function watch_model(p_table text, p_update_of text default null) returns void
language plpgsql as $$
begin
    execute format(
        'create trigger model_changed after insert or delete or update%s on plenum.%I '
        'for each statement execute function plenum.model_changed()',
        coalesce(' of ' || p_update_of, ''), p_table);
    execute format(
        'create trigger model_emptied after truncate on plenum.%I '
        'for each statement execute function plenum.model_changed()', p_table);
end $$;

do $$
declare
    t text;
begin
    for t in
        select tablename from pg_tables
        where schemaname = 'plenum' and tablename <> all (array[
            'model_change', 'activity', 'alert', 'diag_sample', 'diag_week', 'job_run',
            'page_time', 'node_report', 'quality_building', 'quality_point',
            'quality_point_day', 'quality_finding', 'point_stream', 'point_stream_batch',
            'auth_event', 'credential_event', 'user_session', 'acquisition_node'
        ])
    loop
        perform plenum.watch_model(t);
    end loop;
end $$;

-- a node that asks for its configs writes when it asked and what it runs
-- on its own row, every minute: only what a person sets counts
select watch_model('acquisition_node', 'code, label, kind, host, notes');
