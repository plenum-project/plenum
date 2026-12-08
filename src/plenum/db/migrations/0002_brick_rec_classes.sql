-- 0002_brick_rec_classes
--
-- Brick 1.4+ deprecates its own Location classes in favor of RealEstateCore
-- (REC), which the Brick release now bundles: rec:Site > rec:Building >
-- rec:Level > rec:Room, with ~90 room subclasses. The 0001 seed used the
-- deprecated classes. This migration:
--
--   * reshapes `brick_class` to hold the real ontology (multiple parents,
--     deprecation, replacement, label) loaded by `plenum brick-load`;
--   * marks the 0001 seed rows deprecated with their REC replacements;
--   * seeds the REC core so a fresh database works before brick-load runs.
--
-- Class names are now referenced by CURIE (`rec:Room`, `brick:AHU`). A bare
-- local name is still accepted by the loader when it resolves to exactly one
-- non-deprecated class.

set search_path = plenum, public;

alter table brick_class drop constraint brick_class_parent_iri_fkey;
alter table brick_class drop column parent_iri;
alter table brick_class drop constraint brick_class_local_name_key;
alter table brick_class
    add column curie       text,
    add column label       text,
    add column deprecated  boolean not null default false,
    add column replaced_by text;

create table brick_subclass (
    class_iri  text not null references brick_class (iri) on delete cascade,
    parent_iri text not null references brick_class (iri) on delete cascade,
    primary key (class_iri, parent_iri)
);
create index brick_subclass_parent_idx on brick_subclass (parent_iri);

-- The 0001 seed: all brick: Location classes, all deprecated since 1.4.
update brick_class set
    curie = 'brick:' || local_name,
    deprecated = true,
    replaced_by = case local_name
        when 'Location'      then 'https://w3id.org/rec#Architecture'
        when 'Site'          then 'https://w3id.org/rec#Site'
        when 'Building'      then 'https://w3id.org/rec#Building'
        when 'Wing'          then 'https://w3id.org/rec#Wing'
        when 'Storey'        then 'https://w3id.org/rec#Level'
        when 'Floor'         then 'https://w3id.org/rec#Level'
        when 'Basement'      then 'https://w3id.org/rec#BasementLevel'
        when 'Mezzanine'     then 'https://w3id.org/rec#MezzanineLevel'
        when 'Roof'          then 'https://w3id.org/rec#RoofLevel'
        when 'Space'         then 'https://w3id.org/rec#Space'
        when 'Room'          then 'https://w3id.org/rec#Room'
        when 'Office'        then 'https://w3id.org/rec#Office'
        when 'Lobby'         then 'https://w3id.org/rec#Lobby'
        when 'Hallway'       then 'https://w3id.org/rec#Hallway'
        when 'Zone'          then 'https://w3id.org/rec#Zone'
        when 'HVAC_Zone'     then 'https://w3id.org/rec#HVACZone'
        when 'Lighting_Zone' then 'https://w3id.org/rec#Zone'
        when 'Outdoor_Area'  then 'https://w3id.org/rec#OutdoorSpace'
        when 'Region'        then 'https://w3id.org/rec#Region'
    end
where iri like 'https://brickschema.org/schema/Brick#%';

-- REC core seed (Brick 1.5 / REC 4.0). brick-load fills in the rest.
insert into brick_class (iri, curie, local_name, label, kind, brick_version) values
    ('https://w3id.org/rec#Space',              'rec:Space',              'Space',              'Space',                 'Location', '1.5.0'),
    ('https://w3id.org/rec#Architecture',       'rec:Architecture',       'Architecture',       'Architecture',          'Location', '1.5.0'),
    ('https://w3id.org/rec#Site',               'rec:Site',               'Site',               'Site',                  'Location', '1.5.0'),
    ('https://w3id.org/rec#Building',           'rec:Building',           'Building',           'Building',              'Location', '1.5.0'),
    ('https://w3id.org/rec#Hospital',           'rec:Hospital',           'Hospital',           'Hospital',              'Location', '1.5.0'),
    ('https://w3id.org/rec#SubBuilding',        'rec:SubBuilding',        'SubBuilding',        'Sub-building',          'Location', '1.5.0'),
    ('https://w3id.org/rec#Wing',               'rec:Wing',               'Wing',               'Wing',                  'Location', '1.5.0'),
    ('https://w3id.org/rec#Level',              'rec:Level',              'Level',              'Level',                 'Location', '1.5.0'),
    ('https://w3id.org/rec#BasementLevel',      'rec:BasementLevel',      'BasementLevel',      'Basement level',        'Location', '1.5.0'),
    ('https://w3id.org/rec#MezzanineLevel',     'rec:MezzanineLevel',     'MezzanineLevel',     'Mezzanine level',       'Location', '1.5.0'),
    ('https://w3id.org/rec#RoofLevel',          'rec:RoofLevel',          'RoofLevel',          'Roof level',            'Location', '1.5.0'),
    ('https://w3id.org/rec#Room',               'rec:Room',               'Room',               'Room',                  'Location', '1.5.0'),
    ('https://w3id.org/rec#OutdoorSpace',       'rec:OutdoorSpace',       'OutdoorSpace',       'Outdoor space',         'Location', '1.5.0'),
    ('https://w3id.org/rec#Region',             'rec:Region',             'Region',             'Region',                'Location', '1.5.0'),
    ('https://w3id.org/rec#Zone',               'rec:Zone',               'Zone',               'Zone',                  'Location', '1.5.0'),
    ('https://w3id.org/rec#HVACZone',           'rec:HVACZone',           'HVACZone',           'HVAC zone',             'Location', '1.5.0'),
    ('https://w3id.org/rec#OccupancyZone',      'rec:OccupancyZone',      'OccupancyZone',      'Occupancy zone',        'Location', '1.5.0'),
    ('https://w3id.org/rec#Lobby',              'rec:Lobby',              'Lobby',              'Lobby',                 'Location', '1.5.0'),
    ('https://w3id.org/rec#Hallway',            'rec:Hallway',            'Hallway',            'Hallway',               'Location', '1.5.0'),
    ('https://w3id.org/rec#Office',             'rec:Office',             'Office',             'Office',                'Location', '1.5.0'),
    ('https://w3id.org/rec#ConferenceRoom',     'rec:ConferenceRoom',     'ConferenceRoom',     'Conference room',       'Location', '1.5.0'),
    ('https://w3id.org/rec#Storage',            'rec:Storage',            'Storage',            'Storage',               'Location', '1.5.0'),
    ('https://w3id.org/rec#Laboratory',         'rec:Laboratory',         'Laboratory',         'Laboratory',            'Location', '1.5.0'),
    ('https://w3id.org/rec#UtilitiesRoom',      'rec:UtilitiesRoom',      'UtilitiesRoom',      'Utilities room',        'Location', '1.5.0'),
    ('https://w3id.org/rec#ClimateControlRoom', 'rec:ClimateControlRoom', 'ClimateControlRoom', 'Climate control room',  'Location', '1.5.0'),
    ('https://w3id.org/rec#ElectricityRoom',    'rec:ElectricityRoom',    'ElectricityRoom',    'Electricity room',      'Location', '1.5.0'),
    ('https://w3id.org/rec#HealthcareRoom',     'rec:HealthcareRoom',     'HealthcareRoom',     'Healthcare room',       'Location', '1.5.0'),
    ('https://w3id.org/rec#OperatingRoom',      'rec:OperatingRoom',      'OperatingRoom',      'Operating room',        'Location', '1.5.0'),
    ('https://w3id.org/rec#PharmacyRoom',       'rec:PharmacyRoom',       'PharmacyRoom',       'Pharmacy room',         'Location', '1.5.0'),
    ('https://w3id.org/rec#RadiologyRoom',      'rec:RadiologyRoom',      'RadiologyRoom',      'Radiology room',        'Location', '1.5.0'),
    ('https://w3id.org/rec#TreatmentRoom',      'rec:TreatmentRoom',      'TreatmentRoom',      'Treatment room',        'Location', '1.5.0');

insert into brick_subclass (class_iri, parent_iri) values
    ('https://w3id.org/rec#Architecture',       'https://w3id.org/rec#Space'),
    ('https://w3id.org/rec#Region',             'https://w3id.org/rec#Space'),
    ('https://w3id.org/rec#Site',               'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#Building',           'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#Hospital',           'https://w3id.org/rec#Building'),
    ('https://w3id.org/rec#SubBuilding',        'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#Wing',               'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#Level',              'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#BasementLevel',      'https://w3id.org/rec#Level'),
    ('https://w3id.org/rec#MezzanineLevel',     'https://w3id.org/rec#Level'),
    ('https://w3id.org/rec#RoofLevel',          'https://w3id.org/rec#Level'),
    ('https://w3id.org/rec#Room',               'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#OutdoorSpace',       'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#Zone',               'https://w3id.org/rec#Architecture'),
    ('https://w3id.org/rec#HVACZone',           'https://w3id.org/rec#Zone'),
    ('https://w3id.org/rec#OccupancyZone',      'https://w3id.org/rec#Zone'),
    ('https://w3id.org/rec#Lobby',              'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#Hallway',            'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#Office',             'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#ConferenceRoom',     'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#Storage',            'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#Laboratory',         'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#UtilitiesRoom',      'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#ClimateControlRoom', 'https://w3id.org/rec#UtilitiesRoom'),
    ('https://w3id.org/rec#ElectricityRoom',    'https://w3id.org/rec#UtilitiesRoom'),
    ('https://w3id.org/rec#HealthcareRoom',     'https://w3id.org/rec#Room'),
    ('https://w3id.org/rec#OperatingRoom',      'https://w3id.org/rec#HealthcareRoom'),
    ('https://w3id.org/rec#PharmacyRoom',       'https://w3id.org/rec#HealthcareRoom'),
    ('https://w3id.org/rec#RadiologyRoom',      'https://w3id.org/rec#HealthcareRoom'),
    ('https://w3id.org/rec#TreatmentRoom',      'https://w3id.org/rec#Room');

alter table brick_class alter column curie set not null;
alter table brick_class add constraint brick_class_curie_key unique (curie);

-- Resolve a class by CURIE or bare local name. A bare name must match
-- exactly one non-deprecated class; otherwise null (ambiguous or unknown).
create or replace function resolve_brick_class(p_name text) returns text
language plpgsql stable as $$
declare
    found text;
    n     integer;
begin
    select iri into found from brick_class where curie = p_name;
    if found is not null or p_name like '%:%' then
        return found;
    end if;
    select count(*), min(iri) into n, found
    from brick_class where local_name = p_name and not deprecated;
    return case when n = 1 then found end;
end $$;
