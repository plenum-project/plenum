-- 0008_owner_and_link
--
-- Two things from the second first-use run (2026-11-06):
--
--   setting   key/value settings that belong to the database rather than the
--             host (the secrets file holds the model connection; this holds
--             what the model is *about*). First key: `owner_name` — one
--             Plenum is one owner, and the owner is the root of the tree.
--   link      an operator edit that attaches a source identifier to a
--             location the operator created by hand ("this building is
--             Archibus 1001"), so a later load of that source resolves to it
--             instead of inventing a duplicate or dropping its children as
--             unresolved. The identifier row is the same row a load would
--             have written; origin stays `operator` so it is still visibly
--             hand-made, and the source's name/placement fill in on the next
--             load.

set search_path = plenum, public;

create table setting (
    key         text primary key,
    value       text,
    updated_at  timestamptz not null default now()
);

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink'));
