-- 0.12.0: HVAC zones.
--
-- A zone (rec:HVACZone) is a location and sits in the tree on its floor,
-- which is where Brick's shapes want it: a part of the floor. It is Draft ·
-- Mechanical's — what a supply box feeds and what feeds an exhaust box — and
-- a floor with a zone per box pair is not a spatial tree, so Draft · Spatial
-- reads `location_spatial`: every visible location that is not a zone.
-- (brick:HVAC_Zone is Brick's older name for the same thing.)
set search_path = plenum, public;

create or replace view location_spatial as
select v.id, v.parent_id, v.space_type, v.parent_origin
from location_visible v
join entity e on e.id = v.id
where e.brick_class not in (
    'https://w3id.org/rec#HVACZone',
    'https://brickschema.org/schema/Brick#HVAC_Zone');
