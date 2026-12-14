-- 0.36.0: ASHRAE Standard 223 beside Brick.
--
-- Brick stays the model's ontology: every entity has a Brick class, and the
-- pickers offer Brick's. 223 is a second vocabulary the same model is said
-- in. It is loaded from its release file the way Brick is, and nothing of it
-- is typed into Plenum: classes, mediums, roles and domains are all rows of
-- `s223_class`, so a later release of the standard is a file to load.
--
--   s223_release   the 223 release in use: its file, kept, with its hash
--   s223_class     what the release defines, and which family each is of
--   s223_subclass  each class's parents
--   brick_s223     Brick class -> 223 class, as Plenum ships it
--   brick_s223_own the same, where an owner says otherwise
--   s223_check     the last 223 check of each building
--
-- and one fact the model did not hold: what flows along a `feeds` link.

create table s223_release (
    one        boolean primary key default true check (one),
    version    text not null,            -- the file's own owl:versionInfo
    source     text not null,            -- the file's name, or 'packaged'
    sha256     text not null,
    turtle     bytea,                    -- gzip of the file; null when the packaged copy is in use
    loaded_at  timestamptz not null default now(),
    loaded_by  text,
    previous   text,                     -- what was in use before, in words
    summary    jsonb                     -- what the load changed, as its dry run said
);

-- `family` is the 223 construct a class is, or is a kind of. Medium, Role and
-- Domain are 223's enumerations that Plenum reads; Enumeration is every other.
-- A class a later release no longer has is kept and marked `removed`, because
-- a link may still name it.
create table s223_class (
    iri         text primary key,
    local_name  text not null unique,
    label       text not null,
    definition  text,
    family      text not null check (family in (
                    'Equipment', 'Connection', 'ConnectionPoint', 'Junction', 'Property',
                    'PhysicalSpace', 'DomainSpace', 'Zone', 'System',
                    'Medium', 'Role', 'Domain', 'Enumeration', 'Other')),
    removed     boolean not null default false
);
create index s223_class_family_idx on s223_class (family) where not removed;

create table s223_subclass (
    class_iri   text not null references s223_class (iri) on delete cascade,
    parent_iri  text not null references s223_class (iri) on delete cascade,
    primary key (class_iri, parent_iri)
);

-- The crosswalk. `brick_iri` is not held to `brick_class`: the shipped rows
-- name Brick classes whether or not this install's Brick has them yet.
create table brick_s223 (
    brick_iri   text primary key,
    s223_iri    text not null references s223_class (iri) on delete cascade
);

-- An owner's answer for one Brick class: another 223 class, or none
-- (`s223_iri` null: this class has no 223 class here).
create table brick_s223_own (
    brick_iri   text primary key,
    s223_iri    text references s223_class (iri) on delete cascade,
    note        text,
    set_by      text,
    set_at      timestamptz not null default now()
);

-- What flows along a link, as a 223 medium. Only a `feeds` link has one.
alter table relationship
    add column medium text references s223_class (iri),
    add constraint relationship_medium_check check (medium is null or predicate = 'feeds');

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias',
                      'adjust', 'set_formula', 'set_medium'));

-- The last 223 check of a building: what it found, against which release.
create table s223_check (
    building_id uuid primary key references entity (id) on delete cascade,
    checked_at  timestamptz not null default now(),
    checked_by  text,
    release     text not null,           -- the 223 release, in words
    statements  integer not null,
    seconds     real not null,
    result      jsonb not null
);

select watch_model('s223_release');
select watch_model('s223_class');
select watch_model('s223_subclass');
select watch_model('brick_s223');
select watch_model('brick_s223_own');

-- A person's choices: kept for Activity (0064). The classes are the
-- standard's own and the shipped crosswalk is Plenum's; neither is kept.
create trigger activity_added after insert on plenum.s223_release
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.s223_release
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.s223_release
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();

create trigger activity_added after insert on plenum.brick_s223_own
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.brick_s223_own
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.brick_s223_own
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
