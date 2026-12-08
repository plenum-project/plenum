-- 0.8.5: where a point physically is (decisions 2026-11-10).
--
-- A VAV's zone temperature sensor is the VAV's point — its control input —
-- and it hangs on the wall of one of the rooms the VAV feeds. Brick says
-- both: the equipment hasPoint it, and the point hasLocation that room.
-- `point.location_id` is the OWNER when a space owns the point; this is the
-- other fact, and only an equipment's point has it (a space's point is
-- where its owner is).
set search_path = plenum, public;

alter table point add column located_in uuid references location(id) on delete set null;
alter table point add constraint point_located_in_check
    check (located_in is null or equipment_id is not null);
create index point_located_in_idx on point (located_in) where located_in is not null;
