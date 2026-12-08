-- 0.12.1: approved deviations from Brick.
--
-- Plenum follows Brick. Where Brick's shapes refuse something that is true of
-- the building (a heat exchanger feeding a storage tank or a solar thermal
-- collector: Brick lets HVAC equipment feed only HVAC equipment, a valve or a
-- space), the link stays as built and the finding is approved by a person,
-- one finding at a time, with a reason. The Brick check then reports it as an
-- approved deviation, not a violation.
--
-- A deviation is recorded against the finding: the node Brick named, the link
-- (as `relationship` stores it; '' when the rule is about the node itself),
-- the node at the other end when there is one, and the kind of rule. Revoking
-- keeps the row (who, when); removing the link or either entity removes it.
set search_path = plenum, public;

create table brick_deviation (
    id          uuid primary key default gen_random_uuid(),
    subject_id  uuid not null references entity (id) on delete cascade,
    path        text not null default '',
    object_id   uuid references entity (id) on delete cascade,
    component   text not null,              -- SHACL constraint component: OrConstraintComponent ...
    message     text not null,              -- what Brick said when it was approved
    reason      text not null check (btrim(reason) <> ''),
    approved_by text not null check (btrim(approved_by) <> ''),
    approved_at timestamptz not null default now(),
    revoked_by  text,
    revoked_at  timestamptz,
    check ((revoked_by is null) = (revoked_at is null))
);

-- one approval in force per finding
create unique index brick_deviation_active_idx on brick_deviation
    (subject_id, path, coalesce(object_id, '00000000-0000-0000-0000-000000000000'::uuid), component)
    where revoked_at is null;
create index brick_deviation_object_idx on brick_deviation (object_id);

-- a link that is removed takes its deviation with it
create function brick_deviation_unlink() returns trigger language plpgsql as $$
begin
    delete from plenum.brick_deviation d
    where d.subject_id = old.subject_id and d.path = old.predicate
      and d.object_id = old.object_id;
    return old;
end $$;

create trigger relationship_drops_deviation
    after delete on relationship
    for each row execute function brick_deviation_unlink();
