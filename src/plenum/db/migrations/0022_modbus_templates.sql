-- 0022_modbus_templates
--
-- A Modbus device cannot list its registers, so the points of one device of a
-- model are worked out once — by hand or by the agent, each checked against
-- the live device — and saved as a template for the next device of that
-- model. A template is a named list of point definitions; applying it copies
-- them onto a device, where they are ordinary built points. The copy is not
-- linked back: changing a template later does not change devices it was
-- applied to.

set search_path = plenum, public;

create table modbus_template (
    id          uuid primary key default gen_random_uuid(),
    name        text not null unique,
    description text,
    vendor      text,
    model       text,
    created_by  text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);
create trigger modbus_template_touch before update on modbus_template
    for each row execute function touch_updated_at();

create table modbus_template_point (
    template_id uuid not null references modbus_template (id) on delete cascade,
    name        text not null,
    "table"     text not null check ("table" in
                    ('coil', 'discrete_input', 'input_register', 'holding_register')),
    address     integer not null check (address between 0 and 65535), -- on the wire, from 0
    data_type   text not null,
    byte_order  text not null default 'big' check (byte_order in ('big', 'little')),
    word_swap   boolean not null default false,
    scale       double precision not null default 1,
    unit        text references unit (symbol) on update cascade,
    writable    boolean not null default false,
    description text,
    primary key (template_id, name)
);
