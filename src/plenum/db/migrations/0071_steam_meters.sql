-- 0.30.5: steam meters come with Plenum.
--
-- Brick has no steam meter. An owner could add one (decisions 2026-11-10),
-- and each did, under a name of their own. Two additions to Brick, stored
-- and marked like the water meters of 0035:
--   Steam Meter           under Meter: steam is a utility, as gas is
--   Building Steam Meter  under Steam Meter and Building Meter: the meter a
--                         building's steam total is read from
-- Added only where the Brick parents are loaded; `brick-load` adds them
-- after a load. A Steam Meter an owner already added has the same IRI and
-- is left exactly as it is, with its meters.
set search_path = plenum, public;

insert into brick_class (iri, curie, local_name, label, kind, brick_version)
select 'urn:plenum:own#Steam_Meter', 'own:Steam_Meter', 'Steam_Meter', 'Steam Meter', 'Equipment', 'owner'
from brick_class p
where p.curie = 'brick:Meter' and not p.deprecated
  and not exists (select 1 from brick_class c where c.curie = 'own:Steam_Meter')
on conflict (iri) do nothing;

insert into brick_subclass (class_iri, parent_iri)
select 'urn:plenum:own#Steam_Meter', p.iri
from brick_class p
where p.curie = 'brick:Meter' and not p.deprecated
  and exists (select 1 from brick_class c where c.iri = 'urn:plenum:own#Steam_Meter')
  and not exists (select 1 from brick_subclass s where s.class_iri = 'urn:plenum:own#Steam_Meter')
on conflict do nothing;

insert into brick_class (iri, curie, local_name, label, kind, brick_version)
select 'urn:plenum:own#Building_Steam_Meter', 'own:Building_Steam_Meter', 'Building_Steam_Meter',
       'Building Steam Meter', 'Equipment', 'owner'
from brick_class s
join brick_class b on b.curie = 'brick:Building_Meter' and not b.deprecated
where s.iri = 'urn:plenum:own#Steam_Meter' and not s.deprecated
  and not exists (select 1 from brick_class c where c.curie = 'own:Building_Steam_Meter')
on conflict (iri) do nothing;

insert into brick_subclass (class_iri, parent_iri)
select 'urn:plenum:own#Building_Steam_Meter', p.iri
from brick_class p
where (p.iri = 'urn:plenum:own#Steam_Meter' or p.curie = 'brick:Building_Meter') and not p.deprecated
  and exists (select 1 from brick_class c where c.iri = 'urn:plenum:own#Building_Steam_Meter')
  and not exists (select 1 from brick_subclass s
                  where s.class_iri = 'urn:plenum:own#Building_Steam_Meter')
on conflict do nothing;
