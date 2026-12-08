-- 0009_attribute_vocabulary
--
-- Facts about a location that an operator types in (2026-11-06).
--
-- The rule, so the ontology stays one thing (decisions.md 2026-11-06):
-- Brick + REC are the model; Haystack is a vocabulary Plenum exports to and
-- borrows a name from only where Brick and REC are silent. For attributes
-- that means: a Brick or REC property when one exists, by its own meaning;
-- every standard key records the Brick/REC property IRI it is and the
-- Haystack tag it exports as, so nothing is translated by hand. Checked
-- against Brick 1.5.0 as loaded: the address is REC's (PostalAddress —
-- addressLine1, city, region, postalCode, country), area / coordinates /
-- yearBuilt / buildingPrimaryFunction are Brick's, levelNumber / grossArea /
-- netArea / rentableArea / maxOccupancy are REC's. Only the timezone is in
-- neither, so it is Haystack's `tz`.
--
--   attribute_def   the standard set, per class, seeded here (origin
--                   `plenum`); the owner's own additions (origin `operator`)
--                   join it through `define_attribute`, so a bespoke key
--                   shows as a blank field on every location of its class.
--   attribute_current  now prefers the operator's value: a fact the operator
--                   typed is not overwritten by a reload; the source's value
--                   stays beside it (the detail pane says "archibus says …").
--
-- Keys are Plenum's snake_case names, the same ones the loaders already
-- write (`area`, `level_number`), so a loaded value and a typed value are
-- the same key.

set search_path = plenum, public;

create table attribute_def (
    key            text primary key,
    label          text not null,
    datatype       text not null check (datatype in ('text', 'number', 'integer', 'boolean')),
    unit           text,                   -- default unit shown; the attribute row carries its own
    applies_to     text[] not null,        -- class CURIEs; subclasses inherit (rec:Hospital is a Building)
    brick_property text,                   -- IRI of the Brick/REC property this is, if any
    haystack_tag   text,                   -- the tag it exports as, if any
    grp            text not null default 'general',
    ordinal        int  not null default 100,
    origin         text not null default 'operator' check (origin in ('plenum', 'operator')),
    created_at     timestamptz not null default now()
);

insert into attribute_def (key, label, datatype, unit, applies_to, brick_property, haystack_tag, grp, ordinal, origin) values
  -- address (REC PostalAddress) — buildings, and sites that are one campus
  ('address_line_1', 'Address',        'text',    null, '{rec:Building,rec:Site}', 'https://w3id.org/rec#addressLine1', 'geoAddr',       'address', 10, 'plenum'),
  ('address_line_2', 'Address line 2', 'text',    null, '{rec:Building,rec:Site}', 'https://w3id.org/rec#addressLine2', null,            'address', 11, 'plenum'),
  ('city',           'City',           'text',    null, '{rec:Building,rec:Site}', 'https://w3id.org/rec#city',         'geoCity',       'address', 12, 'plenum'),
  ('region',         'State / region', 'text',    null, '{rec:Building,rec:Site}', 'https://w3id.org/rec#region',       'geoState',      'address', 13, 'plenum'),
  ('postal_code',    'Postal code',    'text',    null, '{rec:Building,rec:Site}', 'https://w3id.org/rec#postalCode',   'geoPostalCode', 'address', 14, 'plenum'),
  ('country',        'Country',        'text',    null, '{rec:Building,rec:Site}', 'https://w3id.org/rec#country',      'geoCountry',    'address', 15, 'plenum'),
  -- place (Brick coordinates; Haystack tz)
  ('latitude',       'Latitude',       'number',  'deg', '{rec:Building,rec:Site}', 'https://brickschema.org/schema/Brick#latitude',  'geoCoord', 'place', 20, 'plenum'),
  ('longitude',      'Longitude',      'number',  'deg', '{rec:Building,rec:Site}', 'https://brickschema.org/schema/Brick#longitude', 'geoCoord', 'place', 21, 'plenum'),
  ('tz',             'Time zone',      'text',    null,  '{rec:Building}',          null,                                              'tz',       'place', 22, 'plenum'),
  -- the building (Brick / REC)
  ('year_built',       'Year built',       'integer', null, '{rec:Building}', 'https://brickschema.org/schema/Brick#yearBuilt',               'yearBuilt',       'building', 30, 'plenum'),
  ('primary_function', 'Primary function', 'text',    null, '{rec:Building}', 'https://brickschema.org/schema/Brick#buildingPrimaryFunction', 'primaryFunction', 'building', 31, 'plenum'),
  -- size (Brick area; REC gross / net / rentable)
  ('area',           'Area',           'number', 'ft²', '{rec:Building,rec:Level,rec:Room}', 'https://brickschema.org/schema/Brick#area', 'area', 'size', 40, 'plenum'),
  ('gross_area',     'Gross area',     'number', 'ft²', '{rec:Building,rec:Level}',          'https://w3id.org/rec#grossArea',            null,   'size', 41, 'plenum'),
  ('net_area',       'Net area',       'number', 'ft²', '{rec:Building,rec:Level,rec:Room}', 'https://w3id.org/rec#netArea',              null,   'size', 42, 'plenum'),
  ('rentable_area',  'Rentable area',  'number', 'ft²', '{rec:Building}',                    'https://w3id.org/rec#rentableArea',         null,   'size', 43, 'plenum'),
  -- levels and rooms (REC)
  ('level_number',     'Level number',     'text',    null, '{rec:Level}', 'https://w3id.org/rec#levelNumber',     'floorNum', 'general', 50, 'plenum'),
  ('max_occupancy',    'Max occupancy',    'integer', null, '{rec:Room}',  'https://w3id.org/rec#maxOccupancy',    null,       'general', 51, 'plenum'),
  ('seating_capacity', 'Seating capacity', 'integer', null, '{rec:Room}',  'https://w3id.org/rec#seatingCapacity', null,       'general', 52, 'plenum');

-- The operator's value wins; then the most confident; then the most recent.
create or replace view attribute_current as
select distinct on (entity_id, key)
    entity_id, key, value, unit, source_system, source_ref, confidence, observed_at
from attribute
order by entity_id, key, (source_system = 'operator') desc, confidence desc, observed_at desc;

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute'));
