-- 0.28.3: the model's count moves for the model only.
--
-- 0.28.2 watched every table but the ones named, and on a real install the
-- count moved all day: a node or an assistant using its token writes when
-- it was last used, a sign-in writes when, the send to the store writes
-- its last run on each building it streams, and the virtual points job
-- writes how far it has worked. None of that is the model, and each one
-- threw away what Home and Publish had kept.
--
-- This takes those writes out, and makes the count say what moved it: the
-- table and the time, shown on Diagnostics, so that a table which moves
-- the count without need is seen on the install and not guessed at.

alter table model_change
    add column at  timestamptz,
    add column tbl text;

create or replace function model_changed() returns trigger language plpgsql as $$
begin
    -- once for a transaction: the setting ends with it, and with a
    -- savepoint that is rolled back, as the row does
    if current_setting('plenum.model_changed', true) is distinct from txid_current()::text then
        insert into plenum.model_change (pid, n, at, tbl)
            values (pg_backend_pid(), 1, clock_timestamp(), tg_table_name)
            on conflict (pid) do update
                set n = plenum.model_change.n + 1, at = excluded.at, tbl = excluded.tbl;
        perform set_config('plenum.model_changed', txid_current()::text, true);
    end if;
    return null;
end $$;

create function unwatch_model(p_table text) returns void language plpgsql as $$
begin
    execute format('drop trigger if exists model_changed on plenum.%I', p_table);
    execute format('drop trigger if exists model_emptied on plenum.%I', p_table);
end $$;

-- who signed in and which token was used when: no kept answer reads them
select unwatch_model('node_token');
select unwatch_model('access_token');
select unwatch_model('app_user');
-- the send's own record of each building it streams; read on every load
select unwatch_model('point_stream_building');

-- a virtual point: what a person sets counts, how far the job has worked
-- (calculated_through, restart, redo_from, redo_to, error) does not
select unwatch_model('virtual_point');
select watch_model('virtual_point', 'formula, inputs, step_s, template_id');
