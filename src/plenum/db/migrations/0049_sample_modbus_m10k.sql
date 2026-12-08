-- 0049: `sample` decodes Modbus MOD10000 points (0.18.12, decisions 2026-12-03).
--
-- Schneider's MOD10000 ("INT32M10K", "INT64M10K") puts four decimal digits
-- in each register, high register first. The node's Modbus driver has no
-- such type, so it reads the registers as the unsigned integer of the same
-- width (uint32 / uint64) and publishes that; the historian keeps it as
-- sent, and the MOD10000 value is made here, where the scale is already
-- applied (0023). Exact: numeric, integer division. A register over 9999,
-- a negative or fractional number, or one too wide for the registers is not
-- MOD10000 and reads as no value. `raw` stays what the node published.
--
-- Only value_num changes; `create or replace` keeps the view's columns.

create or replace function modbus_m10k(v numeric, words int) returns numeric
language sql immutable as $$
    select case
        when v is null or words is null or v < 0 or v <> trunc(v)
             or v >= 65536::numeric ^ words then null
        when bool_or(w > 9999) then null
        else sum(w * 10000::numeric ^ i) end
    from (
        select i, mod(div(v, 65536::numeric ^ i), 65536) as w
        from generate_series(0, words - 1) as i
    ) x
$$;

create or replace view sample as
select
    p.id                                  as point_id,
    (d.ts at time zone 'UTC')             as ts,
    case when p.kind <> 'bool' and jsonb_typeof(v.j) = 'number'
         then (case when m.words is not null
                    then modbus_m10k((v.j #>> '{}')::numeric, m.words)::double precision
                    else (v.j #>> '{}')::double precision end) * s.scale end           as value_num,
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
    select case when k.kind = 'modbus'
                 and jsonb_typeof(cp.attributes #> '{modbus,scale}') = 'number'
                then (cp.attributes #>> '{modbus,scale}')::double precision
                else 1 end as scale
) s
cross join lateral (
    select case when k.kind = 'modbus' then
                case cp.attributes #>> '{modbus,data_type}'
                     when 'int32m10k' then 2
                     when 'int64m10k' then 4 end
           end as words
) m
cross join lateral (
    select
        case when fd.value_string is not null and pg_input_is_valid(fd.value_string, 'jsonb')
             then string_to_array(btrim(fd.value_string::jsonb #>> '{}', '[] '), ',') end as slots,
        -- no companion row: all clear where the driver reports flags, unknown elsewhere
        case when fd.value_string is null and k.kind = 'distech-rest' then false end     as clear
) f;
