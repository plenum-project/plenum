-- 0041_publish
--
-- 0.14.0: the publish of the model (docs/publish.md, decisions 2026-11-16).
--
-- A person publishes a building's area (spatial first; mechanical and
-- utilities follow) or the building list. What Plenum keeps on its side:
--
--   publish        one row per publish: who, when, what, how much. The one
--                  marked `current` is the latest for its building and area,
--                  and its `content_hash` is what "changed since the last
--                  publish" is measured against: the hash of the rows the
--                  model would publish now is compared with it.
--   published_row  the rows of every current publish, as they were written.
--                  The store's tables are always exactly these rows: every
--                  publish reloads the tables from here, so a store that
--                  was emptied or rebuilt is brought back by publishing
--                  anything, and work that is in the model but not yet
--                  published never reaches a reader.
--
-- How the store is reached is five settings (`publish.*` in `setting`) and
-- one credential (`analytics-store`) in the credential store.

set search_path = plenum, public;

create table publish (
    publish_no     bigserial primary key,
    published_at   timestamptz not null default now(),
    published_by   text,
    building_id    uuid,                      -- null: the building list
    building_code  text,
    building_name  text,
    area           text not null
                   check (area in ('buildings', 'spatial', 'mechanical', 'utilities')),
    plenum_version text not null,
    design_version integer not null,
    row_count      integer not null,
    items          integer not null,
    content_hash   text not null,
    current        boolean not null default true,
    check ((area = 'buildings') = (building_id is null))
);
-- one current publish per building and area (and one for the building list)
create unique index publish_current_idx
    on publish (coalesce(building_id, '00000000-0000-0000-0000-000000000000'::uuid), area)
    where current;

create table published_row (
    publish_no bigint not null references publish (publish_no) on delete cascade,
    table_name text not null,
    row        jsonb not null
);
create index published_row_table_idx on published_row (table_name);
create index published_row_publish_idx on published_row (publish_no);
