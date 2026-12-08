-- 0019_point_entity_cleanup
--
-- A model point is two rows: its `entity` and its `point`. Removing an
-- equipment cascaded to its `point` rows (0012) but left their `entity`
-- rows — and the identifier each carries (the historian topic) — behind,
-- so binding the same learned point again failed on the identifier. A point
-- exists only as its binding: whenever its `point` row goes, by whatever
-- path, its entity goes with it. Entities already orphaned are removed.

set search_path = plenum, public;

delete from entity e
where e.kind = 'point'
  and not exists (select 1 from point p where p.id = e.id);

create function point_entity_cleanup() returns trigger
language plpgsql as $$
begin
    delete from plenum.entity where id = old.id;
    return null;
end;
$$;

create trigger point_entity_cleanup
    after delete on point
    for each row execute function point_entity_cleanup();
