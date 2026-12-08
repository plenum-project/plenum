-- 0001_core_model
--
-- The Plenum core model: a Brick-shaped knowledge graph in Postgres.
--
-- Every modeled thing (location, equipment, point, meter) is a row in
-- `entity` with a Brick class. Subtype tables (`location` first; equipment,
-- point and meter follow in later migrations) hold the columns specific to
-- that kind. Everything else about an entity is one of:
--
--   identifier   - what an external system calls it (Archibus code, BACnet
--                  object id, Revit GUID ...). One entity, many identities.
--   attribute    - a fact about it, with provenance: where it came from,
--                  when, and how sure we are. Gaps are a query, not a guess.
--   tag          - Haystack marker/value tags: the field vocabulary.
--   relationship - a Brick edge (feeds, hasPoint, hasLocation ...).
--
-- Location containment (site > building > floor > room) is the one
-- relationship stored structurally, as `location.parent_id`, because every
-- query walks it. The Brick export derives hasPart/isPartOf from it.

create schema if not exists plenum;
set search_path = plenum, public;

-- ---------------------------------------------------------------------------
-- Reference tables
-- ---------------------------------------------------------------------------

create table source_system (
    code        text primary key,
    label       text not null,
    kind        text not null check (kind in ('spatial', 'bms', 'meter', 'document', 'manual', 'other')),
    created_at  timestamptz not null default now()
);

insert into source_system (code, label, kind) values
    ('manual', 'Manual entry', 'manual'),
    ('csv',    'CSV import',   'spatial');

-- Brick classes. Seeded with the Location subtree; the full ontology is
-- loaded from a Brick release by `plenum brick-load` (later migration/tool).
create table brick_class (
    iri           text primary key,
    local_name    text not null unique,
    kind          text not null check (kind in ('Location', 'Equipment', 'Point', 'Collection', 'Other')),
    parent_iri    text references brick_class (iri),
    brick_version text not null
);

insert into brick_class (iri, local_name, kind, parent_iri, brick_version) values
    ('https://brickschema.org/schema/Brick#Location',      'Location',      'Location', null, '1.4'),
    ('https://brickschema.org/schema/Brick#Site',          'Site',          'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#Building',      'Building',      'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#Wing',          'Wing',          'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#Storey',        'Storey',        'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#Floor',         'Floor',         'Location', 'https://brickschema.org/schema/Brick#Storey',   '1.4'),
    ('https://brickschema.org/schema/Brick#Basement',      'Basement',      'Location', 'https://brickschema.org/schema/Brick#Storey',   '1.4'),
    ('https://brickschema.org/schema/Brick#Mezzanine',     'Mezzanine',     'Location', 'https://brickschema.org/schema/Brick#Storey',   '1.4'),
    ('https://brickschema.org/schema/Brick#Roof',          'Roof',          'Location', 'https://brickschema.org/schema/Brick#Storey',   '1.4'),
    ('https://brickschema.org/schema/Brick#Space',         'Space',         'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#Room',          'Room',          'Location', 'https://brickschema.org/schema/Brick#Space',    '1.4'),
    ('https://brickschema.org/schema/Brick#Office',        'Office',        'Location', 'https://brickschema.org/schema/Brick#Space',    '1.4'),
    ('https://brickschema.org/schema/Brick#Lobby',         'Lobby',         'Location', 'https://brickschema.org/schema/Brick#Space',    '1.4'),
    ('https://brickschema.org/schema/Brick#Hallway',       'Hallway',       'Location', 'https://brickschema.org/schema/Brick#Space',    '1.4'),
    ('https://brickschema.org/schema/Brick#Zone',          'Zone',          'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#HVAC_Zone',     'HVAC_Zone',     'Location', 'https://brickschema.org/schema/Brick#Zone',     '1.4'),
    ('https://brickschema.org/schema/Brick#Lighting_Zone', 'Lighting_Zone', 'Location', 'https://brickschema.org/schema/Brick#Zone',     '1.4'),
    ('https://brickschema.org/schema/Brick#Outdoor_Area',  'Outdoor_Area',  'Location', 'https://brickschema.org/schema/Brick#Location', '1.4'),
    ('https://brickschema.org/schema/Brick#Region',        'Region',        'Location', 'https://brickschema.org/schema/Brick#Location', '1.4');

-- Space types are a controlled vocabulary, seeded, not an enum: adopters
-- extend it. Brick has no healthcare room classes, so clinical function lives
-- here (ASHRAE 170 names) while the Brick class stays Room.
create table space_type (
    code     text primary key,
    label    text not null,
    standard text,
    notes    text
);

insert into space_type (code, label, standard) values
    ('office',               'Office',                      null),
    ('conference',           'Conference room',             null),
    ('corridor',             'Corridor',                    null),
    ('mechanical',           'Mechanical room',             null),
    ('electrical',           'Electrical room',             null),
    ('storage',              'Storage',                     null),
    ('restroom',             'Restroom',                    null),
    ('lab',                  'Laboratory',                  null),
    ('operating_room',       'Operating room (Class B/C)',  'ASHRAE 170'),
    ('procedure_room',       'Procedure room',              'ASHRAE 170'),
    ('patient_room',         'Patient room',                'ASHRAE 170'),
    ('icu',                  'Intensive care',              'ASHRAE 170'),
    ('aii_room',             'Airborne infection isolation','ASHRAE 170'),
    ('pe_room',              'Protective environment',      'ASHRAE 170'),
    ('ed_exam',              'Emergency department exam',   'ASHRAE 170'),
    ('pharmacy',             'Pharmacy',                    'ASHRAE 170'),
    ('sterile_processing',   'Sterile processing',          'ASHRAE 170'),
    ('soiled_workroom',      'Soiled workroom',             'ASHRAE 170'),
    ('clean_workroom',       'Clean workroom',              'ASHRAE 170'),
    ('imaging',              'Imaging / radiology',         'ASHRAE 170');

-- ---------------------------------------------------------------------------
-- Entities
-- ---------------------------------------------------------------------------

create table entity (
    id          uuid primary key default gen_random_uuid(),
    kind        text not null check (kind in ('location', 'equipment', 'point', 'meter')),
    brick_class text not null references brick_class (iri),
    name        text not null,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);
create index entity_kind_class_idx on entity (kind, brick_class);

create table location (
    id         uuid primary key references entity (id) on delete cascade,
    parent_id  uuid references location (id),
    space_type text references space_type (code)
);
create index location_parent_idx on location (parent_id);

-- Ancestor closure, derived. "Every room in building X" is one filter on this.
create view location_ancestor as
with recursive walk as (
    select id as location_id, parent_id as ancestor_id, 1 as depth
    from location where parent_id is not null
    union all
    select w.location_id, l.parent_id, w.depth + 1
    from walk w join location l on l.id = w.ancestor_id
    where l.parent_id is not null
)
select location_id, ancestor_id, depth from walk;

-- ---------------------------------------------------------------------------
-- Identity, attributes, tags, relationships
-- ---------------------------------------------------------------------------

create table identifier (
    entity_id     uuid not null references entity (id) on delete cascade,
    source_system text not null references source_system (code),
    external_id   text not null,
    primary key (source_system, external_id),
    unique (entity_id, source_system)
);

create table attribute (
    id            bigserial primary key,
    entity_id     uuid not null references entity (id) on delete cascade,
    key           text not null,
    value         jsonb not null,
    unit          text,
    source_system text not null references source_system (code),
    source_ref    text,                       -- file, record id, document + page
    confidence    real not null default 1.0 check (confidence >= 0 and confidence <= 1),
    observed_at   timestamptz not null default now(),
    recorded_by   text,
    unique (entity_id, key, source_system)
);
create index attribute_entity_key_idx on attribute (entity_id, key);

-- One value per (entity, key): highest confidence, then most recent.
create view attribute_current as
select distinct on (entity_id, key)
    entity_id, key, value, unit, source_system, source_ref, confidence, observed_at
from attribute
order by entity_id, key, confidence desc, observed_at desc;

create table tag (
    entity_id uuid not null references entity (id) on delete cascade,
    tag       text not null,
    value     jsonb,                          -- null = marker tag
    primary key (entity_id, tag)
);

create table relationship (
    subject_id    uuid not null references entity (id) on delete cascade,
    predicate     text not null,              -- Brick local name: feeds, hasPoint, hasLocation ...
    object_id     uuid not null references entity (id) on delete cascade,
    source_system text not null references source_system (code),
    confidence    real not null default 1.0 check (confidence >= 0 and confidence <= 1),
    observed_at   timestamptz not null default now(),
    primary key (subject_id, predicate, object_id)
);
create index relationship_object_idx on relationship (object_id, predicate);

-- ---------------------------------------------------------------------------
-- Housekeeping
-- ---------------------------------------------------------------------------

create or replace function touch_updated_at() returns trigger language plpgsql as $$
begin
    new.updated_at = now();
    return new;
end $$;

create trigger entity_touch before update on entity
    for each row execute function touch_updated_at();
