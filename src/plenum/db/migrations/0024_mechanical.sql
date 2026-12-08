-- 0024_mechanical
--
-- Draft-Mechanical (decisions 2026-11-09): equipment is built on its own,
-- top-down by what feeds what, apart from the spatial tree and apart from
-- the controllers its points come from.
--
-- Nothing new is stored: `relationship` (0001) already holds Brick's
-- `feeds` (equipment -> equipment, equipment -> location) and `hasPart`
-- (equipment -> equipment), and `equipment.location_id` is where the
-- equipment physically is (Brick's hasLocation). This migration adds what
-- keeps those rows honest and lets the edits be logged.

set search_path = plenum, public;

-- A part belongs to one whole: a chiller is a part of one plant.
create unique index relationship_one_whole_idx
    on relationship (object_id) where predicate = 'hasPart';

-- Nothing feeds or contains itself.
alter table relationship
    add constraint relationship_not_self check (subject_id <> object_id);

-- "What feeds X" for every row of the mechanical tree.
create index relationship_predicate_idx on relationship (predicate, subject_id);

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location'));
