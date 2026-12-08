-- 0.8.6: whose unit a model point's is (decisions 2026-11-10).
--
-- A bound point takes its unit from the device it is read from, and takes it
-- again on every learn. An operator can now set a point's unit on the point
-- (a device that reports none, or the wrong one); that answer must outlive
-- the next learn. Same idea as `entity.name_origin`: 'source' follows the
-- device, 'operator' is kept until the operator gives it back.
--
-- This is the label only. Nothing here changes a value: a point relabelled
-- from °C to °F still holds the device's number.
set search_path = plenum, public;

alter table point add column unit_origin text not null default 'source'
    check (unit_origin in ('source', 'operator'));

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit'));
