-- 0.30.7: a point bound to a sync source's point claims that point's history.
--
-- A sync source lists its points by the id it keeps each under, and sends
-- its past data to the landing table under the same id. History import
-- matches a landing row to a point by the point's historian id. From 0.30.7
-- binding fills that id in; this does the same for points bound before it.
-- Only where the point has no historian id yet and nothing else carries the
-- value: one a person typed is left exactly as it is.
set search_path = plenum, public;

insert into identifier (entity_id, source_system, external_id)
select p.id, 'historian', cp.external_id
from point p
join connection_point cp on cp.id = p.connection_point_id
join connection c on c.id = cp.connection_id
where c.kind = 'sync'
  and length(cp.external_id) between 1 and 100
  and not exists (select 1 from identifier i
                  where i.entity_id = p.id and i.source_system = 'historian')
  and not exists (select 1 from identifier i
                  where i.source_system = 'historian' and i.external_id = cp.external_id)
  -- two of one source's sites could list the same id: the first bound keeps it
  and p.id = (select p2.id from point p2
              join connection_point cp2 on cp2.id = p2.connection_point_id
              join connection c2 on c2.id = cp2.connection_id
              where c2.kind = 'sync' and cp2.external_id = cp.external_id
              order by p2.id limit 1);
