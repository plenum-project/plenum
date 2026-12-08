-- 0050: point data (0.19.0; docs/publish.md "Point data", decisions 2026-12-03).
--
-- The model publish sends what a person built. This sends what the devices
-- say, and keeps sending it: a person starts a building's stream, and from
-- then on its samples are copied to the store every few minutes.
--
--   publish.area 'points'   a building's points are published like an area:
--                           the rows a person signed off are kept in
--                           `published_row`, and "changed" is the same hash
--                           comparison as every other area.
--   point_stream_building   the switch: one row per building that was ever
--                           started. `streaming` is whether the job copies
--                           its samples now.
--   point_stream            one row per point that was ever published: how
--                           far its samples have been sent, and its row as
--                           last published. It has no foreign key to `point`
--                           on purpose: a point that is unbound or removed
--                           after it streamed keeps its row here, with
--                           `removed_at`, so the store can still say what
--                           its samples were.
--   point_stream_batch      the batch being sent for a building, written
--                           before it is sent. A run that dies between the
--                           store taking a batch and Postgres recording it
--                           sends the same window again with the same
--                           `sent_at`: identical rows, which the store
--                           refuses as a batch it already has.
--
-- Times of samples here are `timestamp` in UTC, as volttron.data.ts is.
set search_path = plenum, public;

alter table publish drop constraint publish_area_check;
alter table publish
    add constraint publish_area_check
    check (area in ('buildings', 'spatial', 'mechanical', 'utilities', 'wiki', 'points'));

create table point_stream_building (
    building_id  uuid primary key references location (id) on delete cascade,
    streaming    boolean not null default false,
    started_at   timestamptz,
    started_by   text,
    stopped_at   timestamptz,
    stopped_by   text,
    last_run_at  timestamptz,        -- the job's last pass over this building
    last_error   text,               -- why that pass sent nothing; null when it worked
    newest_sent  timestamp           -- the newest sample in the store (UTC)
);

create table point_stream (
    point_id      uuid primary key,   -- no foreign key: it outlives the point
    building_id   uuid not null,
    setup_hash    text not null,      -- what its numbers mean, as last published
    row           jsonb not null,     -- its `point` row as last published
    sent_through  timestamp,          -- every sample up to here is in the store (UTC); null: none yet
    rows_sent     bigint not null default 0,
    removed_at    timestamptz         -- unbound or removed after it streamed; null: current
);
create index point_stream_building_idx on point_stream (building_id);

create table point_stream_batch (
    building_id  uuid primary key,
    after_ts     timestamp not null,  -- the window: samples after this ...
    through_ts   timestamp not null,  -- ... up to and including this (UTC)
    sent_at      timestamptz not null,
    created_at   timestamptz not null default now()
);

-- How long Postgres keeps a sample that is in the store (an admin's setting).
insert into setting (key, value) values ('publish.sample_days', '90')
on conflict (key) do nothing;

-- `sample` gains the time as it is stored (`ts_stored`, UTC, no zone): the
-- column volttron.data is partitioned and indexed by. A reader that filters
-- on `ts` filters on an expression and reads every day ever kept; the
-- streaming job filters on this and reads the days it asks for. Everything
-- else is 0049's view, unchanged.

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
    coalesce(btrim(f.slots[4]) <> '', f.clear)  as out_of_service,
    d.ts                                  as ts_stored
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
