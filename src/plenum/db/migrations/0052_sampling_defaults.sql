-- 0052: the defaults Plenum ships with, by kind of value (0.19.2).
--
-- 0.19.1 shipped one default: every point, every sample. A binary point is
-- not a number: what it says is when it changed, and a row a minute saying
-- "still on" says nothing. So the defaults are by kind of value:
--
--   number (analog)     every sample
--   bool (binary)       on change, and at least every hour
--   enum (multi-state)  on change, and at least every hour
--   anything else       every sample   (the rule for `all`, as before)
--
-- They are ordinary rules: an owner sets any of them to something else, and
-- a rule on a class still decides before a kind does. A kind an owner has
-- already given a rule keeps it.
--
-- For a building whose point data is streaming, this is a change like any
-- other rule: it reads as changed, and its binary and multi-state points
-- are kept on change from the publish a person makes of them.
set search_path = plenum, public;

insert into sampling_rule (target, value_kind, keep, minutes, heartbeat_minutes, set_by)
values ('kind', 'number', 'every', null, null, 'plenum'),
       ('kind', 'bool', 'change', null, 60, 'plenum'),
       ('kind', 'enum', 'change', null, 60, 'plenum')
on conflict do nothing;
