-- 0026_point_names
--
-- Points in Draft-Mechanical (decisions 2026-11-09, built 2026-11-10): a
-- point is dragged from a controller onto an equipment — or, when it
-- measures a space itself, onto that space — and is named there from Brick's
-- point classes. Two things the tables have to hold to.

set search_path = plenum, public;

-- A point belongs to an equipment or to a space, never both and never
-- neither. (0011 only said "at least one".)
alter table point drop constraint point_check;
alter table point
    add constraint point_owner_check check (num_nonnulls(equipment_id, location_id) = 1);

-- So a space that goes takes the points that measured it, as an equipment
-- already does (ON DELETE SET NULL would leave a point with no owner, which
-- the check above refuses — and the delete of the space with it).
alter table point drop constraint point_location_id_fkey;
alter table point
    add constraint point_location_id_fkey
    foreign key (location_id) references location(id) on delete cascade;
