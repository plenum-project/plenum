-- 0.49.1: a point can be marked as a running total (docs/publish.md, `point`).
--
-- An energy or a usage point is one of two things under one Brick class: a
-- running total, like a meter's dial, or the amount used in each interval.
-- A reader has to know which: the first is subtracted, the second summed.
--
--   point.totalized   true or false is somebody's word on this point. Null is
--                     nobody's, and the default rule applies: a number point
--                     of an energy or usage class that Plenum reads from a
--                     device is a running total, any other point is not
--                     (ops/totalized.py, the one place the rule is).
--
-- It is a mark and no more: no sample is changed or converted by it, and the
-- setup hash does not read it, so marking a point does not hold its samples.
-- `point` is kept by Activity (0064) and moves the model's count of changes
-- (0066) already, for every column.

set search_path = plenum, public;

alter table point add column totalized boolean;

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
                      'set_service', 'leave_check', 'ask_again', 'set_totalized'));
