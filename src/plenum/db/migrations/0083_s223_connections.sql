-- 0.39.0: read a complete ASHRAE 223 model in.
--
-- 0.36.0 said the model in 223 as far as Brick's own facts go. 223 says more:
-- each equipment's inlets and outlets (connection points), the ducts, pipes
-- and wires between them (connections), where they branch (junctions), the
-- part of a room a system serves (domain spaces), and for each property what
-- it measures and where. A project that hands over a 223 file hands over all
-- of that, and Plenum had nowhere to put it.
--
-- These tables hold it, shaped as the standard has it. Nothing here is drawn
-- by hand yet: rows arrive by reading a file in (`s223_import`), and every row
-- names the import it came from, so an import can be taken out again whole.
-- What a file says that no table holds is kept as it was said
-- (`s223_import_rest`) and written back out with the rest.

set search_path = plenum, public;

-- One 223 file read into one building.
create table s223_import (
    id          uuid primary key default gen_random_uuid(),
    building_id uuid not null references location (id) on delete cascade,
    source      text not null,               -- the file's name
    sha256      text not null,
    statements  integer not null,            -- in the file
    summary     jsonb not null,              -- what it made, matched and kept
    things      text[] not null default '{}',-- the IRIs given a row here
    loaded_at   timestamptz not null default now(),
    loaded_by   text
);
create index s223_import_building_idx on s223_import (building_id);

-- What the file said that no table here holds, as it was said (gzip
-- N-Triples), so that nothing a project handed over is lost.
create table s223_import_rest (
    import_id uuid primary key references s223_import (id) on delete cascade,
    rest      bytea not null
);

-- An equipment, space, zone or point that a file named: its IRI there, and its
-- exact 223 class (the crosswalk would give the general one). `made` says the
-- import created it; false, it was already in the model and the file matched it.
create table s223_thing (
    entity_id  uuid primary key references entity (id) on delete cascade,
    import_id  uuid not null references s223_import (id) on delete cascade,
    iri        text not null,
    s223_class text references s223_class (iri),
    made       boolean not null,
    unique (import_id, iri)
);

-- What 223 has that Brick does not: a junction (where a duct or pipe
-- branches) and a domain space (the part of a room one system serves).
create table s223_node (
    id          uuid primary key default gen_random_uuid(),
    building_id uuid not null references location (id) on delete cascade,
    import_id   uuid references s223_import (id) on delete cascade,
    kind        text not null check (kind in ('junction', 'domain_space')),
    s223_class  text not null references s223_class (iri),
    name        text not null,
    iri         text,
    medium      text references s223_class (iri),   -- a junction's
    domain      text references s223_class (iri),   -- a domain space's: HVAC, lighting
    space_id    uuid references location (id) on delete set null,  -- the room that encloses it
    zone_id     uuid references location (id) on delete set null   -- the zone it belongs to
);
create index s223_node_building_idx on s223_node (building_id);

-- A duct, a pipe, a wire: what runs between connection points.
create table s223_connection (
    id          uuid primary key default gen_random_uuid(),
    building_id uuid not null references location (id) on delete cascade,
    import_id   uuid references s223_import (id) on delete cascade,
    s223_class  text not null references s223_class (iri),
    name        text not null,
    iri         text,
    medium      text references s223_class (iri)
);
create index s223_connection_building_idx on s223_connection (building_id);

-- A connection point: an inlet, an outlet or a two-way opening of an
-- equipment, a junction or a domain space, and the connection it is on.
create table s223_port (
    id            uuid primary key default gen_random_uuid(),
    building_id   uuid not null references location (id) on delete cascade,
    import_id     uuid references s223_import (id) on delete cascade,
    entity_id     uuid references entity (id) on delete cascade,
    node_id       uuid references s223_node (id) on delete cascade,
    s223_class    text not null references s223_class (iri),
    direction     text not null check (direction in ('in', 'out', 'both')),
    name          text not null,
    iri           text,
    medium        text references s223_class (iri),
    connection_id uuid references s223_connection (id) on delete set null,
    maps_to       uuid references s223_port (id) on delete set null,
    check (num_nonnulls(entity_id, node_id) = 1)
);
create index s223_port_entity_idx on s223_port (entity_id) where entity_id is not null;
create index s223_port_node_idx on s223_port (node_id) where node_id is not null;
create index s223_port_connection_idx on s223_port (connection_id) where connection_id is not null;
create index s223_port_building_idx on s223_port (building_id);

-- What 223 says of a point that a Plenum point does not hold: the quantity
-- it is (QUDT), the sensor that observes it and where that sensor looks, and,
-- where the file says the property of something Plenum's point cannot belong
-- to (a connection point, a connection, a domain space), which.
create table s223_point (
    point_id      uuid primary key references point (id) on delete cascade,
    quantity_kind text,
    sensor_iri    text,
    sensor_name   text,
    sensor_class  text references s223_class (iri),
    at_port       uuid references s223_port (id) on delete set null,
    at_connection uuid references s223_connection (id) on delete set null,
    at_node       uuid references s223_node (id) on delete set null,
    at_entity     uuid references entity (id) on delete set null,
    of_port       uuid references s223_port (id) on delete set null,
    of_connection uuid references s223_connection (id) on delete set null,
    of_node       uuid references s223_node (id) on delete set null
);

-- A link (part of, feeds) that reading a file made, so that taking the
-- import out takes the link out. The link itself is a `relationship` like
-- any other, with the source system below.
-- `medium_only`: the link was there already with no medium, and the file
-- said what flows along it; taking the import out takes only that back.
insert into source_system (code, label, kind) values ('s223', 'ASHRAE 223 file', 'document')
on conflict (code) do nothing;

create table s223_link (
    import_id  uuid not null references s223_import (id) on delete cascade,
    subject_id uuid not null,
    predicate  text not null,
    object_id  uuid not null,
    medium_only boolean not null default false,
    primary key (import_id, subject_id, predicate, object_id),
    foreign key (subject_id, predicate, object_id)
        references relationship (subject_id, predicate, object_id) on delete cascade
);

select watch_model('s223_link');
select watch_model('s223_import');
select watch_model('s223_import_rest');
select watch_model('s223_thing');
select watch_model('s223_node');
select watch_model('s223_connection');
select watch_model('s223_port');
select watch_model('s223_point');

-- Reading a file in, and taking it out, are a person's acts: kept for Activity.
create trigger activity_added after insert on plenum.s223_import
    referencing new table as changed for each statement
    execute function plenum.activity_added();
create trigger activity_removed after delete on plenum.s223_import
    referencing old table as changed for each statement
    execute function plenum.activity_removed();
create trigger activity_changed after update on plenum.s223_import
    referencing new table as changed old table as was for each statement
    execute function plenum.activity_changed();
