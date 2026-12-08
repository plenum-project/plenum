-- 0015: what VOLTTRON's Postgres historian needs of schema volttron (0.5.3).
--
-- Rehearsed against volttron-postgresql-historian 2.0.0rc6 (decisions
-- 2026-11-07): on start it runs CREATE TABLE IF NOT EXISTS data/topics and
-- CREATE INDEX IF NOT EXISTS idx_data ON data (ts). Postgres checks
-- ownership before "if not exists", so the historian's role must own the
-- tables, and the index must already exist so nothing is created. The
-- role's search_path is set to volttron (runbook §8.1), so its unqualified
-- "data" and "topics" are ours; a table_prefix would have put new tables in
-- public instead.
--
-- Ownership moves only when the role exists and the migrating role is a
-- member of it (runbook: create role volttron; grant volttron to plenum;
-- then plenum migrate). volttron_adopt_historian_role() is also run by
-- `plenum conn maintain`, so a role created after this migration is picked
-- up on the next maintenance run.

create index if not exists idx_data on volttron.data (ts);

create or replace function volttron_adopt_historian_role(role_name text default 'volttron')
returns boolean language plpgsql as $$
begin
    if not exists (select 1 from pg_roles where rolname = role_name) then
        return false;
    end if;
    if not pg_has_role(current_user, role_name, 'MEMBER') then
        raise notice 'role % exists but % is not a member of it: grant % to %;',
            role_name, current_user, role_name, current_user;
        return false;
    end if;
    execute format('grant usage, create on schema volttron to %I', role_name);
    execute format('alter table volttron.data owner to %I', role_name);
    execute format('alter table volttron.topics owner to %I', role_name);
    execute format('alter sequence volttron.topics_topic_id_seq owner to %I', role_name);
    begin  -- members cannot alter the role itself; the runbook's superuser step does this
        execute format('alter role %I set search_path = volttron', role_name);
    exception when insufficient_privilege then
        raise notice 'set the search_path yourself: alter role %I set search_path = volttron;', role_name;
    end;
    return true;
end $$;

select volttron_adopt_historian_role();

-- The driver publishes BACnet binary values as 1/0 (rehearsal, 2026-11-07),
-- so a bool point's samples arrived in value_num. The view now reads the
-- point's kind: a bool point's number or string is a value_bool.
create or replace view sample as
select
    p.id                                  as point_id,
    (d.ts at time zone 'UTC')             as ts,
    case when p.kind <> 'bool' and jsonb_typeof(v.j) = 'number'
         then (v.j #>> '{}')::double precision end                                      as value_num,
    case when jsonb_typeof(v.j) = 'boolean' then (v.j #>> '{}')::boolean
         when p.kind = 'bool' and jsonb_typeof(v.j) = 'number' then (v.j #>> '{}')::double precision <> 0
         when p.kind = 'bool' and jsonb_typeof(v.j) = 'string'
              then lower(v.j #>> '{}') in ('true', 'active', 'on', '1') end            as value_bool,
    case when p.kind <> 'bool' and jsonb_typeof(v.j) = 'string' then (v.j #>> '{}') end as value_text,
    d.value_string                        as raw
from volttron.data d
join volttron.topics t on t.topic_id = d.topic_id
join point p on p.topic = t.topic_name
cross join lateral (
    select case when pg_input_is_valid(d.value_string, 'jsonb')
                then d.value_string::jsonb end as j
) v;
