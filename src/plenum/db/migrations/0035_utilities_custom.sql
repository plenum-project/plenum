-- 0.11.8: Draft · Utilities — things only a meter knows, and water meters by use.
--
-- 1. A meter measures things that are not mechanical equipment: an MRI, a
--    transformer, a breaker panel. They are made in Draft · Utilities, are
--    equipment like any other (Brick: a meter measures an Equipment, a
--    Location or a Collection), take a Historian ID, and stay out of Draft ·
--    Mechanical. `metered_only` is the mark that keeps them out.
-- 2. Water meters by what the water is for. Brick has Water Meter, Hot Water
--    Meter and Chilled Water Meter and nothing finer, so these seven are
--    additions to Brick, each under the Brick class it is a kind of — the way
--    an owner adds "Steam Meter" (decisions 2026-11-10), and marked the same
--    way. Added only where the Brick parent is loaded; `brick-load` adds them
--    after a load, so a fresh install gets them too.
set search_path = plenum, public;

alter table equipment add column if not exists metered_only boolean not null default false;

insert into brick_class (iri, curie, local_name, label, kind, brick_version)
select 'urn:plenum:own#' || v.local, 'own:' || v.local, v.local, v.label, 'Equipment', 'owner'
from (values
    ('Irrigation_Water_Meter',   'Irrigation Water Meter',   'brick:Water_Meter'),
    ('Domestic_Water_Meter',     'Domestic Water Meter',     'brick:Water_Meter'),
    ('Fire_Water_Meter',         'Fire Water Meter',         'brick:Water_Meter'),
    ('Reclaimed_Water_Meter',    'Reclaimed Water Meter',    'brick:Water_Meter'),
    ('Makeup_Water_Meter',       'Makeup Water Meter',       'brick:Water_Meter'),
    ('Heating_Hot_Water_Meter',  'Heating Hot Water Meter',  'brick:Hot_Water_Meter'),
    ('Domestic_Hot_Water_Meter', 'Domestic Hot Water Meter', 'brick:Hot_Water_Meter')
) as v(local, label, parent)
join brick_class p on p.curie = v.parent and not p.deprecated
on conflict (iri) do nothing;

insert into brick_subclass (class_iri, parent_iri)
select 'urn:plenum:own#' || v.local, p.iri
from (values
    ('Irrigation_Water_Meter',   'brick:Water_Meter'),
    ('Domestic_Water_Meter',     'brick:Water_Meter'),
    ('Fire_Water_Meter',         'brick:Water_Meter'),
    ('Reclaimed_Water_Meter',    'brick:Water_Meter'),
    ('Makeup_Water_Meter',       'brick:Water_Meter'),
    ('Heating_Hot_Water_Meter',  'brick:Hot_Water_Meter'),
    ('Domestic_Hot_Water_Meter', 'brick:Hot_Water_Meter')
) as v(local, parent)
join brick_class p on p.curie = v.parent and not p.deprecated
where exists (select 1 from brick_class c where c.iri = 'urn:plenum:own#' || v.local)
  and not exists (select 1 from brick_subclass s where s.class_iri = 'urn:plenum:own#' || v.local)
on conflict do nothing;
