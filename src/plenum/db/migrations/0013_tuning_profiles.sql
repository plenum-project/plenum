-- 0013_tuning_profiles
--
-- Tuning is a named profile per source kind, not a number on every device
-- (the operator, 2026-11-07, from the tuning policies of the historian in use): "30 s",
-- "1 min", "5 min" with the kind's knobs, and each connection points at
-- one. Changing the profile changes every device on it. Existing
-- connections keep their behaviour: a profile is made for each distinct
-- (kind, interval, cov) in use and assigned, then the per-device columns go.

set search_path = plenum, public;

create table tuning_profile (
    id          uuid primary key default gen_random_uuid(),
    kind        text not null check (kind in ('bacnet', 'distech-rest', 'modbus', 'jasper')),
    name        text not null,
    interval_s  integer not null check (interval_s > 0),
    use_cov     boolean not null default false,
    config      jsonb not null default '{}',   -- the kind's knobs: max_per_request, timeout, cov_lifetime ...
    notes       text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    unique (kind, name)
);
create trigger tuning_profile_touch before update on tuning_profile
    for each row execute function touch_updated_at();

alter table connection add column tuning_id uuid references tuning_profile (id);

-- carry existing settings over as profiles
insert into tuning_profile (kind, name, interval_s, use_cov)
select distinct c.kind,
       case when c.interval_s % 60 = 0 then (c.interval_s / 60)::text || ' min'
            else c.interval_s::text || ' s' end
       || case when c.use_cov then ' + COV' else '' end,
       c.interval_s, c.use_cov
from connection c
on conflict (kind, name) do nothing;

update connection c set tuning_id = t.id
from tuning_profile t
where t.kind = c.kind and t.interval_s = c.interval_s and t.use_cov = c.use_cov;

-- a default per kind so a new connection always has one
insert into tuning_profile (kind, name, interval_s, use_cov) values
    ('bacnet', '1 min', 60, false),
    ('distech-rest', '1 min', 60, false),
    ('modbus', '1 min', 60, false),
    ('jasper', '1 min', 60, false)
on conflict (kind, name) do nothing;

alter table connection alter column tuning_id set not null;
create index connection_tuning_idx on connection (tuning_id);

-- the views read interval through the profile now
drop view node_status;
drop view connection_status;

alter table connection drop column interval_s;
alter table connection drop column use_cov;

create view connection_status as
select
    c.id,
    c.node_id,
    c.network_id,
    c.kind,
    c.label,
    c."group",
    c.address,
    c.device_instance,
    c.device_path,
    c.tuning_id,
    t.name                                        as tuning,
    t.interval_s,
    t.use_cov,
    c.enabled,
    c.equipment_id,
    c.vendor,
    c.model,
    c.learned_at,
    c.pushed_at,
    (select count(*) from connection_point cp
      where cp.connection_id = c.id and cp.missing_since is null) as learned_points,
    (select count(*) from point p
      join connection_point cp on cp.id = p.connection_point_id
      where cp.connection_id = c.id)                              as bound_points,
    (select max(d.ts at time zone 'UTC')
       from point p
       join connection_point cp on cp.id = p.connection_point_id
       join volttron.topics tp on tp.topic_name = p.topic
       join volttron.data d on d.topic_id = tp.topic_id
      where cp.connection_id = c.id)                              as last_sample_at
from connection c
join tuning_profile t on t.id = c.tuning_id;

create view node_status as
select
    n.id,
    n.code,
    n.label,
    n.host,
    (select count(*) from connection c where c.node_id = n.id)                     as connections,
    (select count(*) from connection c where c.node_id = n.id and c.enabled)       as enabled,
    (select count(*) from point p
       join connection_point cp on cp.id = p.connection_point_id
       join connection c on c.id = cp.connection_id
      where c.node_id = n.id)                                                       as bound_points,
    (select max(cs.last_sample_at) from connection_status cs where cs.node_id = n.id) as last_sample_at,
    (select count(*) from volttron.data d
       join volttron.topics t on t.topic_id = d.topic_id
       join point p on p.topic = t.topic_name
       join connection_point cp on cp.id = p.connection_point_id
       join connection c on c.id = cp.connection_id
      where c.node_id = n.id and d.ts >= (now() at time zone 'UTC') - interval '24 hours') as samples_24h
from acquisition_node n;
