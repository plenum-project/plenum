-- 0.45.4: a point that rightly has no unit, and a check a person left as it is
-- (docs/data-integration.md, Needs attention).
--
-- Every number point with no unit counted as missing one, so a request count
-- or a cycle count was listed forever. Two answers take it off the list:
--
--   point.no_unit          a person said this point has no unit. It is a fact
--                          about the point, kept beside its unit, and changes
--                          nothing that is published: the unit sent to the
--                          store stays empty, and the setup hash does not read
--                          this column, so the point is not held. Giving the
--                          point a unit clears it.
--   brick_class.no_unit    the class has no unit by nature, from the ontology:
--                          true for a count (`plenum brick-load` reads it from
--                          the release: the class carries Brick's Count tag, or
--                          its quantity is one Brick defines as a dimensionless
--                          number with no unit to give it), true for a class an
--                          owner added and said so, null where the ontology is
--                          silent. A class under one that has no unit has none
--                          either. Null asks nothing: the point is asked.
--   brick_class.quantity   the quantity Brick gives the class (`brick:hasQuantity`,
--                          its last segment: Temperature, Speed), read by
--                          brick-load. A unit is suggested from the units other
--                          points of the same quantity carry in the model.
--
-- The three Brick count classes are set here for a database whose Brick is
-- already loaded, as brick-load would set them; quantities wait for the next
-- brick-load.
--
--   point_check_left       a check a person answered "leave it" (Needs
--                          attention, Wrong type): the point is not listed for
--                          that check again until someone asks again.

set search_path = plenum, public;

alter table point add column no_unit boolean not null default false;

alter table brick_class
    add column no_unit  boolean,
    add column quantity text;

update brick_class set no_unit = true
where curie in ('brick:Occupancy_Count_Sensor', 'brick:On_Off_Cycle_Count_Sensor',
                'brick:Power_Cycle_Count_Sensor');

create table point_check_left (
    point_id uuid not null references point (id) on delete cascade,
    check_kind text not null check (check_kind in ('type')),
    left_by  text,
    left_at  timestamptz not null default now(),
    primary key (point_id, check_kind)
);

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias',
                      'adjust', 'set_formula', 'set_medium', 'set_loop_direction',
                      'set_service', 'leave_check', 'ask_again'));

select watch_model('point_check_left');
