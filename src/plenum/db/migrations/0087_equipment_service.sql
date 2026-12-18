-- 0.45.0: equipment in service, or out of service.
--
-- An equipment taken out of service (a chiller decommissioned, an air handler
-- shut down for a season of works) is still the equipment it was: its history
-- is kept and read, and it may come back. What changes is what Plenum asks
-- of it: its points are no longer read from their devices, it is left out of
-- what wants a person (data quality, device status, Home), and the analytics
-- store is told, so analytics leave it out from that day.
--
-- The status and the day it changed are on the equipment; who changed it and
-- every change before are in the edit log (`operator_edit`, action
-- `set_service`), as every other edit is. A meter is equipment and takes it
-- too. A controller that serves several equipment is not a column here: it
-- keeps being read for the others.

set search_path = plenum, public;

alter table equipment
    add column in_service         boolean not null default true,
    add column service_changed_on date,     -- the day it went out (or came back)
    add column service_changed_by text,
    add column service_note       text;

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias',
                      'adjust', 'set_formula', 'set_medium', 'set_loop_direction',
                      'set_service'));

-- A device's bound points and its newest sample leave out the points of
-- equipment out of service: those are not read, and a device whose only
-- points they are is not a device gone quiet. Same columns as 0065.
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
      left join equipment q on q.id = p.equipment_id
      where cp.connection_id = c.id
        and coalesce(q.in_service, true))                         as bound_points,
    (select max(newest.ts at time zone 'UTC')
       from point p
       join connection_point cp on cp.id = p.connection_point_id
       left join equipment q on q.id = p.equipment_id
       join volttron.topics tp on tp.topic_name = p.topic
       cross join lateral (
           select d.ts from volttron.data d
            where d.topic_id = tp.topic_id
            order by d.ts desc limit 1) newest
      where cp.connection_id = c.id
        and coalesce(q.in_service, true))                         as last_sample_at
from connection c
join tuning_profile t on t.id = c.tuning_id;
