-- 0084_air_change_units
--
-- 0.40.2: "ACH" and its longer spellings are air changes per hour, which is
-- the unit Plenum ships as /h. A source that writes the unit that way had its
-- air change rate history left out of a copy, and its points showed the unit
-- as unmapped.
--
-- Aliases only: no unit is added. A spelling an operator has already mapped
-- keeps the operator's mapping.

set search_path = plenum, public;

insert into unit_alias (key, symbol) values
    ('ach', '/h'),
    ('ac/h', '/h'),
    ('ac/hr', '/h'),
    ('airchangesperhour', '/h'),
    ('airchangeperhour', '/h'),
    ('1/h', '/h'),
    ('/hr', '/h'),
    ('h⁻¹', '/h')
on conflict (key) do nothing;
