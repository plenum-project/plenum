-- 0012_equipment_cascade
--
-- Removing a location that holds equipment, or an equipment that has
-- points, must not fail on a foreign key: the equipment loses its place
-- (it still exists, unplaced), the points go with their equipment (they
-- exist only as the binding). Found building the Tree's equipment branch.

set search_path = plenum, public;

alter table equipment drop constraint equipment_location_id_fkey;
alter table equipment
    add constraint equipment_location_id_fkey
    foreign key (location_id) references location (id) on delete set null;

alter table point drop constraint point_equipment_id_fkey;
alter table point
    add constraint point_equipment_id_fkey
    foreign key (equipment_id) references equipment (id) on delete cascade;

alter table point drop constraint point_location_id_fkey;
alter table point
    add constraint point_location_id_fkey
    foreign key (location_id) references location (id) on delete set null;
