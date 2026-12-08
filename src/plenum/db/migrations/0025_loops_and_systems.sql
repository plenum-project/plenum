-- 0025_loops_and_systems
--
-- What an equipment is fed *with* (decisions 2026-11-10). A plant can feed
-- chilled water and heating water; Brick's `feeds` carries no medium, and
-- Plenum does not add one. Brick's own answer is the loop — "a collection
-- of connected equipment; part of a System" — and the system above it:
--
--   Heat Recovery Hot Water System      (how the building makes hot water)
--     hasPart  HW loop                  (one piping circuit)
--       hasPart  the plant, the air handlers, the reheat VAVs
--
-- An equipment is on every loop it is connected to; what a `feeds` link
-- carries is read from the loops both ends share. Loops and systems are
-- entities of kind 'collection' (allowed since 0001) with a Brick
-- Collection class; membership is `hasPart` in `relationship`.

set search_path = plenum, public;

-- Where a loop or system belongs (Brick's hasLocation), so one building's
-- loops can be shown without the rest. Optional, like an equipment's.
create table collection (
    id          uuid primary key references entity(id) on delete cascade,
    location_id uuid references location(id) on delete set null
);
create index collection_location_idx on collection (location_id);

-- 0024 let anything be a part of one whole only. That is right for an
-- equipment's parts and wrong for loops: an air handler is on the chilled
-- water loop, the hot water loop and an air loop at once. The one-whole
-- rule is now kept by the operation (it depends on what the whole is),
-- not by an index that cannot tell a plant from a loop.
drop index relationship_one_whole_idx;
