-- 0018: status flags on `sample` (0.6.0, decisions 2026-11-09).
--
-- BACnet status flags — in-alarm, fault, overridden, out-of-service — say
-- whether a value can be trusted. The Distech driver (0.2) reads them with
-- the value and publishes a companion topic `<point topic>.statusFlags`
-- holding the four-slot string ("[,fault,,]") only while a flag is set,
-- plus one "[,,,]" when it clears. So for a Distech point a missing
-- companion means all clear (false); for any other kind nothing is read,
-- and the flags are unknown (null).
--
-- The new columns are added at the end so `create or replace` keeps the
-- view's existing columns as they were.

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
    d.value_string                        as raw,
    coalesce(btrim(f.slots[1]) <> '', f.clear)  as in_alarm,
    coalesce(btrim(f.slots[2]) <> '', f.clear)  as fault,
    coalesce(btrim(f.slots[3]) <> '', f.clear)  as overridden,
    coalesce(btrim(f.slots[4]) <> '', f.clear)  as out_of_service
from volttron.data d
join volttron.topics t on t.topic_id = d.topic_id
join point p on p.topic = t.topic_name
left join connection_point cp on cp.id = p.connection_point_id
left join connection k on k.id = cp.connection_id
left join volttron.topics ft on ft.topic_name = p.topic || '.statusFlags'
left join volttron.data fd on fd.topic_id = ft.topic_id and fd.ts = d.ts
cross join lateral (
    select case when pg_input_is_valid(d.value_string, 'jsonb')
                then d.value_string::jsonb end as j
) v
cross join lateral (
    select
        case when fd.value_string is not null and pg_input_is_valid(fd.value_string, 'jsonb')
             then string_to_array(btrim(fd.value_string::jsonb #>> '{}', '[] '), ',') end as slots,
        -- no companion row: all clear where the driver reports flags, unknown elsewhere
        case when fd.value_string is null and k.kind = 'distech-rest' then false end     as clear
) f;
