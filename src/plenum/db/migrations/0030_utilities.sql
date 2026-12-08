-- 0.11.0: Draft · Utilities (decisions 2026-11-10).
--
-- A meter is equipment whose Brick class is a Meter. Two links, both Brick's
-- own, are stored as relationships like `feeds` and `hasPart` and need no
-- table: `hasSubMeter` (a meter and the meters under it) and `meters` (what
-- a meter measures: a building, a space or an equipment).
--
-- What this adds is what an owner writes on a meter:
--
--  * two identifier systems. An identifier is an entity's id in a named
--    system, unique in that system, the way a room carries its code in the
--    space-management system. Every owner has its own number for a meter
--    and the utility's account number for it; neither is in Brick.
--  * `virtual_meter`: Brick's isVirtualMeter, a meter that is calculated
--    from others, not read from a device. The mark only: the calculation is
--    designed with points.
set search_path = plenum, public;

insert into source_system (code, label, kind) values
    ('meter-id',        'Meter ID',        'meter'),
    ('utility-account', 'Utility account', 'meter')
on conflict (code) do nothing;

insert into attribute_def
    (key, label, datatype, unit, applies_to, brick_property, haystack_tag, grp, ordinal, origin)
values
    ('virtual_meter', 'Virtual meter', 'boolean', null, '{brick:Meter}',
     'https://brickschema.org/schema/Brick#isVirtualMeter', null, 'utility', 10, 'plenum')
on conflict (key) do nothing;

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier'));
