-- 0.26.0: Activity (docs/activity.md).
--
-- Who changed what, and when: one place for it, whichever way the change
-- was made (the web app, the agent in it, an assistant over MCP, the
-- command line).
--
-- The database keeps it itself. A trigger on each table that holds the
-- model or the setup adds to `activity` whenever rows of that table are
-- added, changed or removed by a connection that says who it is working
-- for (`plenum.actor`, set by `plenum.db.connect`). A connection that says
-- nothing is Plenum's own scheduled work or a node, and writes nothing
-- here. No screen, tool or command has to remember to record anything, and
-- a table added later is covered by adding it to the list at the foot (a
-- test fails until it is listed here or named as not kept).
--
--   activity   one row for each (transaction, table, kind, what was done)
--     txid, at   the transaction and when it began: together they are one
--                change as a person made it
--     actor      who: a username, or 'cli:<login>' from the command line
--     via        how: 'web', 'agent', 'assistant' (MCP), 'cli'
--     tbl        the table
--     kind       for `entity` rows, the entity's kind (location, equipment,
--                point ...); empty for other tables
--     op         'I' added, 'U' changed, 'D' removed
--     n          how many rows
--     labels     the names of up to five of them, never a secret: a name,
--                a label, a code, a username or a setting's key

set search_path = plenum, public;

create table activity (
    id      bigint generated always as identity primary key,
    txid    bigint not null,
    at      timestamptz not null,
    actor   text not null,
    via     text not null,
    tbl     text not null,
    kind    text not null default '',
    op      char(1) not null check (op in ('I', 'U', 'D')),
    n       integer not null,
    labels  jsonb not null default '[]',
    unique (txid, at, tbl, kind, op)
);
create index activity_at on activity (at desc, id desc);

-- What a row is called, for a person. Only ever a name: never a value, a
-- hash or a ciphertext.
create function activity_label(j jsonb) returns text
language sql stable as $$
    select coalesce(
        nullif(j->>'name', ''), nullif(j->>'label', ''), nullif(j->>'code', ''),
        nullif(j->>'username', ''), nullif(j->>'building_name', ''),
        -- a row about an entity is called by the entity's name
        (select e.name from plenum.entity e
          where e.id::text = coalesce(j->>'entity_id', j->>'point_id', j->>'building_id',
                                      j->>'subject_id')),
        nullif(j->>'key', ''), nullif(j->>'symbol', ''),
        (select e.name from plenum.entity e where e.id::text = j->>'id'),
        nullif(j->>'tag', ''), nullif(j->>'token', ''))
$$;

create function activity_keep(p_tbl text, p_op text, p_rows jsonb) returns void
language plpgsql as $$
declare
    who text := nullif(current_setting('plenum.actor', true), '');
begin
    if who is null or p_rows is null then
        return;
    end if;
    insert into plenum.activity (txid, at, actor, via, tbl, kind, op, n, labels)
    select txid_current(), transaction_timestamp(), who,
           coalesce(nullif(current_setting('plenum.via', true), ''), 'unknown'),
           p_tbl, r.kind, p_op, count(*),
           coalesce(jsonb_agg(label) filter (where label is not null and i <= 5), '[]')
    from (
        select case when p_tbl = 'entity' then coalesce(j->>'kind', '') else '' end as kind,
               plenum.activity_label(j) as label,
               row_number() over (
                   partition by case when p_tbl = 'entity' then coalesce(j->>'kind', '') else '' end
               ) as i
        from jsonb_array_elements(p_rows) j
    ) r
    group by r.kind
    on conflict (txid, at, tbl, kind, op) do update
    set n = plenum.activity.n + excluded.n,
        labels = case
            when jsonb_array_length(plenum.activity.labels) >= 5 then plenum.activity.labels
            else (select coalesce(jsonb_agg(x), '[]') from (
                      select x from jsonb_array_elements(plenum.activity.labels || excluded.labels) x
                      limit 5) s)
        end;
end
$$;

-- Most of what a big load does is one row a statement, thousands of times
-- over, in one transaction. Once the transaction's row for a table has its
-- five names, a further statement only adds to the count.
create function activity_more(p_tbl text, p_op text, p_n bigint) returns boolean
language plpgsql as $$
begin
    if p_tbl = 'entity' or p_n = 0 then
        return p_n = 0;
    end if;
    update plenum.activity set n = n + p_n
    where txid = txid_current() and at = transaction_timestamp()
      and tbl = p_tbl and kind = '' and op = p_op and jsonb_array_length(labels) >= 5;
    return found;
end
$$;

create function activity_added() returns trigger language plpgsql as $$
begin
    if nullif(current_setting('plenum.actor', true), '') is null then
        return null;
    end if;
    if not plenum.activity_more(tg_table_name, 'I', (select count(*) from changed)) then
        perform plenum.activity_keep(tg_table_name, 'I', (select jsonb_agg(to_jsonb(c)) from changed c));
    end if;
    return null;
end $$;

create function activity_removed() returns trigger language plpgsql as $$
begin
    if nullif(current_setting('plenum.actor', true), '') is null then
        return null;
    end if;
    if not plenum.activity_more(tg_table_name, 'D', (select count(*) from changed)) then
        perform plenum.activity_keep(tg_table_name, 'D', (select jsonb_agg(to_jsonb(c)) from changed c));
    end if;
    return null;
end $$;

-- A changed row counts only when something in it is different: a statement
-- that sets a row to what it already was is not a change, and neither is
-- one that only moves the row's own `updated_at`.
create function activity_changed() returns trigger language plpgsql as $$
declare
    rows jsonb;
begin
    if nullif(current_setting('plenum.actor', true), '') is null then
        return null;
    end if;
    select jsonb_agg(j) into rows from (
        select to_jsonb(c) - 'updated_at' as j from changed c
        except all
        select to_jsonb(w) - 'updated_at' from was w
    ) d;
    if rows is not null
       and not plenum.activity_more(tg_table_name, 'U', jsonb_array_length(rows)) then
        perform plenum.activity_keep(tg_table_name, 'U', rows);
    end if;
    return null;
end $$;

-- The tables whose changes are kept. Left out on purpose: what Plenum's own
-- jobs write (samples, findings as found, diagnostics, alerts), what is
-- only a copy or a draft (published rows, proposals, import plans, Brick's
-- classes), sign-in and credential events (they have their own trails) and
-- sessions.
do $$
declare
    t text;
begin
    foreach t in array array[
        'entity', 'location', 'equipment', 'point', 'relationship', 'collection',
        'attribute', 'attribute_def', 'attribute_choice', 'tag', 'alt_name', 'alias',
        'source_mapping', 'load_run', 'missing_review',
        'acquisition_node', 'connection', 'connection_point', 'tuning_profile',
        'modbus_template', 'unit_alias', 'node_token', 'credential',
        'virtual_point', 'virtual_template', 'point_value_setting', 'point_history_correction',
        'quality_rule', 'quality_check', 'quality_finding', 'quality_correction',
        'sampling_rule', 'point_stream_building',
        'wiki_page', 'publish', 'brick_deviation', 'brick_release',
        'setting', 'app_user', 'access_token'
    ] loop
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
