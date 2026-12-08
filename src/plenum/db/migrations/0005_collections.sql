-- 0005_collections
--
-- REC distinguishes spaces (rec:Site, rec:Building ...), which nest in the
-- location tree, from collections (rec:Portfolio, rec:Campus, rec:RealEstate),
-- which group spaces by business meaning and may cross the tree. A portfolio
-- that holds six sites is a collection entity with `rec:includes`
-- relationships to its members (REC's membership predicate; SHACL requires
-- it). `relationship.predicate` therefore takes a CURIE for non-Brick
-- predicates; a bare name still means brick:<name>.

set search_path = plenum, public;

alter table entity drop constraint entity_kind_check;
alter table entity add constraint entity_kind_check
    check (kind in ('location', 'equipment', 'point', 'meter', 'collection'));

insert into brick_class (iri, curie, local_name, label, kind, brick_version) values
    ('https://w3id.org/rec#Collection', 'rec:Collection', 'Collection', 'Collection', 'Collection', '1.5.0'),
    ('https://w3id.org/rec#Portfolio',  'rec:Portfolio',  'Portfolio',  'Portfolio',  'Collection', '1.5.0'),
    ('https://w3id.org/rec#Campus',     'rec:Campus',     'Campus',     'Campus',     'Collection', '1.5.0'),
    ('https://w3id.org/rec#RealEstate', 'rec:RealEstate', 'RealEstate', 'Real estate','Collection', '1.5.0')
on conflict (iri) do nothing;

insert into brick_subclass (class_iri, parent_iri) values
    ('https://w3id.org/rec#Portfolio',  'https://w3id.org/rec#Collection'),
    ('https://w3id.org/rec#Campus',     'https://w3id.org/rec#Collection'),
    ('https://w3id.org/rec#RealEstate', 'https://w3id.org/rec#Collection')
on conflict do nothing;
