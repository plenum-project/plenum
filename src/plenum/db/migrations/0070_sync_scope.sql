-- 0.30.2: what a person sets on a sync source, and asks of it.
--
-- scope: the one project (database, tenant) at the source that this sync
--   source is for. A source system may hold several; a sender says which it
--   runs in with every call, and one that names another is refused. Null:
--   any.
-- points_asked_at: a person asked for the point list (Learn). The sender is
--   told at its next call and sends it; the ask is answered once a whole
--   list has ended after it (sync_contact.points_at).
--
-- A table of its own: sync_contact is the sender's side and has no row
-- until the sender first calls.

set search_path = plenum, public;

create table sync_setting (
    node_id          uuid primary key references acquisition_node (id) on delete cascade,
    scope            text,
    points_asked_at  timestamptz,
    points_asked_by  text
);

-- A person's change: kept for Activity like the rest of the setup (0064).
create trigger activity_added after insert on plenum.sync_setting
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.sync_setting
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.sync_setting
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
