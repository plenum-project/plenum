-- 0044_equipment_attributes
--
-- 0.17.9: facts about an equipment (decisions.md 2026-11-20).
--
-- The attribute table has always been keyed to any entity; only the keys and
-- the tools were for locations. This seeds the standard set for equipment,
-- by the rule of 0009: a Brick or REC property when one exists, by its own
-- meaning. Brick 1.5.0 makes every brick:Equipment a rec:Asset, and REC's
-- Asset carries the model number, the serial number, the asset tag and the
-- installation and commissioning dates. Those five are REC's.
--
--   manufacturer   is REC's `manufacturedBy`. REC's value is an organization
--                  (a rec:Agent); what is kept here is that organization's
--                  name, as text (ASHRAE 223P, a draft, names the maker as
--                  text too).
--   control_type   is Plenum's own, the one standard key in none of Brick,
--                  REC and Haystack: how the equipment is controlled, through
--                  the BAS or not at all (a mechanical valve set by a
--                  screw). Brick, REC and 223P say this only by what is
--                  absent (no point, no actuator), which cannot be told from
--                  "not connected yet". A fixed list, so a count can use it.
--
-- A meter is equipment (brick:Meter), so a meter takes these too.
--
-- The Brick export writes area and height only, so none of these is in the
-- Turtle yet; they are published to the analytics store with the equipment.
--
-- An owner who already defined one of these keys keeps their label and
-- datatype; the key becomes a standard one and applies to equipment as well.

set search_path = plenum, public;

insert into attribute_def
    (key, label, datatype, unit, applies_to, brick_property, haystack_tag, grp, ordinal, origin)
values
  ('manufacturer',       'Manufacturer',  'text', null, '{brick:Equipment}', 'https://w3id.org/rec#manufacturedBy',    null, 'asset', 10, 'plenum'),
  ('model_number',       'Model',         'text', null, '{brick:Equipment}', 'https://w3id.org/rec#modelNumber',       null, 'asset', 11, 'plenum'),
  ('serial_number',      'Serial number', 'text', null, '{brick:Equipment}', 'https://w3id.org/rec#serialNumber',      null, 'asset', 12, 'plenum'),
  ('asset_tag',          'Asset tag',     'text', null, '{brick:Equipment}', 'https://w3id.org/rec#assetTag',          null, 'asset', 13, 'plenum'),
  ('installation_date',  'Installed',     'text', null, '{brick:Equipment}', 'https://w3id.org/rec#installationDate',  null, 'asset', 14, 'plenum'),
  ('commissioning_date', 'Commissioned',  'text', null, '{brick:Equipment}', 'https://w3id.org/rec#commissioningDate', null, 'asset', 15, 'plenum'),
  ('control_type',       'Control',       'text', null, '{brick:Equipment}', null,                                    null, 'asset', 20, 'plenum')
on conflict (key) do update set
    applies_to = array(
        select distinct c from unnest(attribute_def.applies_to || excluded.applies_to) as c order by c
    ),
    brick_property = excluded.brick_property,
    grp = excluded.grp,
    ordinal = excluded.ordinal,
    origin = 'plenum';

insert into attribute_choice (key, value, ordinal) values
  ('control_type', 'BAS', 0),
  ('control_type', 'None (mechanical)', 1)
on conflict (key, value) do nothing;
