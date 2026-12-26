-- 0.49.1: a meter can be marked as measuring generation (docs/publish.md, `meter`).
--
--   equipment.generation   true: this meter measures something the site
--                          produces, such as solar electricity or solar hot
--                          water. False, the default: something it uses.
--                          Only a meter can carry it (ops/utilities.py).
--
-- It is a mark and no more: how a building's total is formed does not read it.
-- `equipment` is kept by Activity (0064) and moves the model's count of changes
-- (0066) already, for every column.

set search_path = plenum, public;

alter table equipment add column generation boolean not null default false;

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
                      'set_service', 'leave_check', 'ask_again', 'set_totalized',
                      'set_generation'));
