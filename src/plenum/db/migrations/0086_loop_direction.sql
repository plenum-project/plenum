-- 0.45.0: a stated direction on a join between two loops.
--
-- Since 0.43.0 two loops are joined by equipment on both (a heat exchanger,
-- a building's entry pumps), and which supplies which is worked out from
-- what is on them: the side with the chillers or the plant, else the one
-- reaching more buildings. That is right most of the time and is still the
-- default. Where it is wrong, or where the water goes both ways (a building
-- with its own plant that feeds the campus loop and takes from it), a person
-- says so, and what they said wins.
--
-- One row per pair of loops, only when stated. Taking the row away goes back
-- to "worked out". `both_ways`: each loop supplies the other; which one is
-- `supplier_id` then says nothing.

set search_path = plenum, public;

create table loop_supply (
    supplier_id uuid not null references collection (id) on delete cascade,
    supplied_id uuid not null references collection (id) on delete cascade,
    both_ways   boolean not null default false,
    stated_by   text,
    stated_at   timestamptz not null default now(),
    primary key (supplier_id, supplied_id),
    check (supplier_id <> supplied_id)
);
-- a pair has one stated direction, whichever way round it was said
create unique index loop_supply_pair_idx
    on loop_supply (least(supplier_id, supplied_id), greatest(supplier_id, supplied_id));

do $$
begin
    execute 'create trigger activity_added after insert on plenum.loop_supply '
        'referencing new table as changed for each statement '
        'execute function plenum.activity_added()';
    execute 'create trigger activity_removed after delete on plenum.loop_supply '
        'referencing old table as changed for each statement '
        'execute function plenum.activity_removed()';
    execute 'create trigger activity_changed after update on plenum.loop_supply '
        'referencing new table as changed old table as was for each statement '
        'execute function plenum.activity_changed()';
end $$;

select watch_model('loop_supply');

-- stating or clearing a direction is an operator's edit, logged on the loop
alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias',
                      'adjust', 'set_formula', 'set_medium', 'set_loop_direction'));
