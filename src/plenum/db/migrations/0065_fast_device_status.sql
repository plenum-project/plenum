-- 0.28.1: the device and node lists no longer read every stored sample.
--
-- `connection_status.last_sample_at` was a max over every sample of every
-- point of the device, so each load of Data sources, of the node list and
-- of Home (which reads both) read the whole samples table. On an install
-- holding a few days of samples that took seconds, and it grew with the
-- samples held, not with the model.
--
-- A topic's newest sample is the last entry of its (topic_id, ts) index.
-- The view now asks for that one row a topic and takes the newest of them.
-- Same columns, same values. `node_status` reads this view and needs no
-- change of its own.

set search_path = plenum, public;

create or replace view connection_status as
select
    c.id,
    c.node_id,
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
    (c.address like 'bacnet://unknown/%')         as route_unknown,
    (select count(*) from connection_point cp
      where cp.connection_id = c.id and cp.missing_since is null) as learned_points,
    (select count(*) from point p
      join connection_point cp on cp.id = p.connection_point_id
      where cp.connection_id = c.id)                              as bound_points,
    (select max(newest.ts at time zone 'UTC')
       from point p
       join connection_point cp on cp.id = p.connection_point_id
       join volttron.topics tp on tp.topic_name = p.topic
       cross join lateral (
           select d.ts from volttron.data d
            where d.topic_id = tp.topic_id
            order by d.ts desc limit 1) newest
      where cp.connection_id = c.id)                              as last_sample_at
from connection c
join tuning_profile t on t.id = c.tuning_id;
