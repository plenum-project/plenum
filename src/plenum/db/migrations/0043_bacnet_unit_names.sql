-- 0043_bacnet_unit_names
--
-- 0.16.1: the BACnet library (bacpypes3 0.1) spells some engineering units
-- differently and names many more. A device read with it reports the new
-- spelling, so four units Plenum ships stopped resolving and showed as
-- unmapped. They resolve again, under both spellings:
--
--   kiloohms, megaohms                    were kilohms, megohms
--   watts-per-square-meter-per-kelvin     was watts-per-square-meter-degree-kelvin
--   watts-per-meter-per-kelvin            was watts-per-meter-per-degree-kelvin
--
-- Four of the newly named units are units Plenum already ships, exactly:
-- delta-degrees-celsius is Δ°C, and a joule per second is a watt.
--
-- Aliases only: no unit is added. A spelling an operator has already mapped
-- keeps the operator's mapping.

set search_path = plenum, public;

insert into unit_alias (key, symbol) values
    ('kiloohms', 'kΩ'),
    ('megaohms', 'MΩ'),
    ('wattspersquaremeterperkelvin', 'W/m²K'),
    ('wattspermeterperkelvin', 'W/mK'),
    ('deltadegreescelsius', 'Δ°C'),
    ('joulespersecond', 'W'),
    ('kilojoulespersecond', 'kW'),
    ('megajoulespersecond', 'MW')
on conflict (key) do nothing;
