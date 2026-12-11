-- 0014_bacnet_uri
--
-- A BACnet device's address is one URI that carries its own route (the
-- operator, 2026-11-07, the form operators already read):
--     bacnet://10.0.0.11/202201
--     bacnet://10.0.0.201/101004?dnet=1010&dadr=04
-- so the network table and its router column go: nothing to keep in step
-- with reality. Existing addresses are rewritten; a routed device whose
-- network had a router gets it as the host, otherwise the host is
-- 'unknown' until someone fills it in (Data sources popup or the agent).

set search_path = plenum, public;

drop view node_status;
drop view connection_status;

-- IP devices: bacnet://ip[:port]/instance
update connection c
set address = 'bacnet://' || c.address || '/' || c.device_instance::text
where c.kind = 'bacnet'
  and c.address ~ '^\d{1,3}(\.\d{1,3}){3}(:\d+)?$'
  and c.device_instance is not null;

-- routed devices: bacnet://<router or unknown>/instance?dnet=N&dadr=HEX
update connection c
set address = 'bacnet://' || coalesce(n.router_address, 'unknown') || '/' || c.device_instance::text
    || '?dnet=' || split_part(c.address, ':', 1)
    || '&dadr=' || upper(
         case
           when split_part(c.address, ':', 2) ~ '^0x' then substr(split_part(c.address, ':', 2), 3)
           when split_part(c.address, ':', 2) ~ '^\d{1,3}$'
             then lpad(to_hex(split_part(c.address, ':', 2)::int), 2, '0')
           else split_part(c.address, ':', 2)
         end)
from network n
where n.id = c.network_id
  and c.kind = 'bacnet'
  and c.address ~ '^\d+:'
  and c.device_instance is not null;

alter table connection drop column network_id;
drop table network;

create view connection_status as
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
