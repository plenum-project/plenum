-- 0.18.3: a point of a loop or a system.
--
-- A fan's speed command is the fan's. The duct static pressure two exhaust
-- fans hold together, and the setpoint they hold it to, are neither fan's:
-- they are the exhaust system's. The same goes for a secondary chilled water
-- loop's differential pressure and a domestic hot water loop's return
-- temperature. Until now such a point had to be put on one of the equipment
-- (wrong) or left out.
--
-- Brick keeps `isPointOf` for equipment, locations and spaces; a loop or a
-- system has a point as a part ("Loop hasPart Point" is in its shape). So a
-- point's owner is now exactly one of three: an equipment, a space, or a
-- loop or system, and the last is exported as `hasPart`.
set search_path = plenum, public;

-- The point goes with its loop, as it goes with its equipment (0012).
alter table point add column collection_id uuid references collection (id) on delete cascade;
create index point_collection_idx on point (collection_id) where collection_id is not null;

alter table point drop constraint point_owner_check;
alter table point add constraint point_owner_check
    check (num_nonnulls(equipment_id, location_id, collection_id) = 1);
