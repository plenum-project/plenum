-- 0.11.7: three places the model said a thing its own way, and Brick's way.
--
-- Found by validating the model against the Brick release that is loaded
-- (2026-11-13). Nothing an operator built is lost or rebuilt: the same links,
-- said the way Brick says them.
--
-- 1. What a plant, a loop or a system groups is `rec:includes`, not
--    `brick:hasPart`. Brick: "Plants must use rec:includes instead of
--    brick:hasPart for logical grouping", and the same of loops and systems.
--    `hasPart` stays what it is for an equipment made of other equipment (an
--    air handler and its fans).
-- 2. The Brick release that was loaded is kept, so the model is validated
--    against the same Brick it was built from. The validator used the copy
--    packaged with `brickschema`, which can trail the published release of
--    the same version number: classes the model used were unknown to it.
--
-- (A point's room is exported as `isPointOf`, not `hasLocation`: that is the
-- export only, `point.located_in` holds what it held.)
set search_path = plenum, public;

with recursive plant as (
    select iri from brick_class where curie = 'brick:Plant'
    union
    select s.class_iri from brick_subclass s join plant on s.parent_iri = plant.iri
),
grouping_subject as (
    select e.id from entity e
    where e.kind = 'collection' or e.brick_class in (select iri from plant)
)
update relationship r set predicate = 'rec:includes'
where r.predicate = 'hasPart'
  and r.subject_id in (select id from grouping_subject)
  and not exists (
      select 1 from relationship d
      where d.subject_id = r.subject_id and d.object_id = r.object_id
        and d.predicate = 'rec:includes');

-- a link that was already there both ways keeps the one Brick means
with recursive plant as (
    select iri from brick_class where curie = 'brick:Plant'
    union
    select s.class_iri from brick_subclass s join plant on s.parent_iri = plant.iri
)
delete from relationship r
using entity e
where e.id = r.subject_id and r.predicate = 'hasPart'
  and (e.kind = 'collection' or e.brick_class in (select iri from plant));

-- The Brick release as loaded from a file (`plenum brick-load --file`): one
-- row, the file's own text, gzipped. Absent when the packaged copy is loaded.
create table if not exists brick_release (
    one        boolean primary key default true check (one),
    version    text not null,
    source     text not null,            -- the file's name, not its path
    sha256     text not null,
    turtle     bytea not null,           -- gzip of the Turtle file
    loaded_at  timestamptz not null default now()
);
