-- 0059: a bound point's value can be adjusted and converted (0.21.0,
-- docs/data-integration.md, Scaling and unit conversion).
--
-- Until now only a Modbus register had a scale. A point of any device gets:
--
--   adjust_mul, adjust_div, adjust_add   the value is multiplied, divided,
--                 then added to. "Divide by 10" is adjust_div = 10, kept as a
--                 divisor so 723 reads 72.3 and not 72.30000000000001.
--   convert_from  the unit the device's value is in, when it is to be kept in
--                 another: the value is then converted to `point.unit`.
--
-- Both are applied in `sample`, where the Modbus scale already is, so every
-- reader of a sample (the stream to the store, the last value on a screen)
-- gets the finished value. `raw` stays what the node published. The adjustment
-- comes first: it puts the device's number right, in the device's unit.
--
-- The conversion factors are QUDT's (qudt:conversionMultiplier and
-- qudt:conversionOffset of each unit's `qudt_iri`, from QUDT's unit
-- vocabulary, read 2026-12-05): SI = (value + offset) * multiplier. `dimension`
-- is QUDT's dimension vector. Two units convert when they are the same
-- `quantity` here and the same dimension, and both have a factor. Not from QUDT,
-- and why:
--   rpm    QUDT's factor is to radians a second; the list here files rpm
--          with Hz and /min (frequency), where a revolution is a cycle: 1/60.
--   lm, cd left without a factor: the same dimension, not the same thing.
--   Δ°F, Δ°C, ΔK  have no QUDT unit here; a difference has no offset.
--   pH, dB, dBA, NTU  QUDT gives no factor (0): not converted.

alter table unit
    add column to_si     double precision,
    add column si_offset double precision not null default 0,
    add column dimension text;

update unit u set to_si = v.m, si_offset = v.o, dimension = v.d
from (values
    ('m/s²', 1.0, 0, 'A0E0L1I0M0H0T-2D0'),  -- acceleration
    ('L/h', 2.7777777777777776e-07, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('L/min', 1.6666666666666667e-05, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('L/s', 0.001, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('cfh', 7.86579072e-06, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('cfm', 0.0004719474432, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('cfs', 0.028316846592, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('ft³/day', 3.2774128e-07, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('gal/h', 1.0515032733333334e-06, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('gal/min', 6.30901964e-05, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('galUK/min', 7.576816666666667e-05, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('mL/s', 1e-06, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('m³/day', 1.1574074074074073e-05, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('m³/h', 0.0002777777777777778, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('m³/min', 0.016666666666666666, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('m³/s', 1.0, 0, 'A0E0L3I0M0H0T-1D0'),  -- air or liquid flow
    ('deg', 0.017453292519943295, 0, 'A0E0L0I0M0H0T0D1'),  -- angle
    ('rad', 1.0, 0, 'A0E0L0I0M0H0T0D1'),  -- angle
    ('rad/s', 1.0, 0, 'A0E0L0I0M0H0T-1D0'),  -- angle
    ('MVAh', 3600000000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- apparent energy
    ('VAh', 3600.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- apparent energy
    ('kVAh', 3600000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- apparent energy
    ('MVA', 1000000.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- apparent power
    ('VA', 1.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- apparent power
    ('kVA', 1000.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- apparent power
    ('cm²', 0.0001, 0, 'A0E0L2I0M0H0T0D0'),  -- area
    ('ft²', 0.09290304, 0, 'A0E0L2I0M0H0T0D0'),  -- area
    ('in²', 0.00064516, 0, 'A0E0L2I0M0H0T0D0'),  -- area
    ('m²', 1.0, 0, 'A0E0L2I0M0H0T0D0'),  -- area
    ('ppb', 1e-09, 0, 'A0E0L0I0M0H0T0D1'),  -- concentration
    ('ppm', 1e-06, 0, 'A0E0L0I0M0H0T0D1'),  -- concentration
    ('°C·day', 86400.0, 0, 'A0E0L0I0M0H1T1D0'),  -- degree days
    ('°F·day', 48000.0, 0, 'A0E0L0I0M0H1T1D0'),  -- degree days
    ('g/m³', 0.001, 0, 'A0E0L-3I0M1H0T0D0'),  -- density
    ('kg/m³', 1.0, 0, 'A0E0L-3I0M1H0T0D0'),  -- density
    ('mg/L', 0.001, 0, 'A0E0L-3I0M1H0T0D0'),  -- density
    ('mg/m³', 1e-06, 0, 'A0E0L-3I0M1H0T0D0'),  -- density
    ('µg/m³', 1e-09, 0, 'A0E0L-3I0M1H0T0D0'),  -- density
    ('A', 1.0, 0, 'A0E1L0I0M0H0T0D0'),  -- electrical
    ('F', 1.0, 0, 'A0E2L-2I0M-1H0T4D0'),  -- electrical
    ('H', 1.0, 0, 'A0E-2L2I0M1H0T-2D0'),  -- electrical
    ('MV', 1000000.0, 0, 'A0E-1L2I0M1H0T-3D0'),  -- electrical
    ('MΩ', 1000000.0, 0, 'A0E-2L2I0M1H0T-3D0'),  -- electrical
    ('S', 1.0, 0, 'A0E2L-2I0M-1H0T3D0'),  -- electrical
    ('S/m', 1.0, 0, 'A0E2L-3I0M-1H0T3D0'),  -- electrical
    ('V', 1.0, 0, 'A0E-1L2I0M1H0T-3D0'),  -- electrical
    ('kV', 1000.0, 0, 'A0E-1L2I0M1H0T-3D0'),  -- electrical
    ('kΩ', 1000.0, 0, 'A0E-2L2I0M1H0T-3D0'),  -- electrical
    ('mA', 0.001, 0, 'A0E1L0I0M0H0T0D0'),  -- electrical
    ('mS', 0.001, 0, 'A0E2L-2I0M-1H0T3D0'),  -- electrical
    ('mV', 0.001, 0, 'A0E-1L2I0M1H0T-3D0'),  -- electrical
    ('mΩ', 0.001, 0, 'A0E-2L2I0M1H0T-3D0'),  -- electrical
    ('µS', 1e-06, 0, 'A0E2L-2I0M-1H0T3D0'),  -- electrical
    ('Ω', 1.0, 0, 'A0E-2L2I0M1H0T-3D0'),  -- electrical
    ('BTU', 1055.05585262, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('J', 1.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('MBTU', 1055055852.62, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('MJ', 1000000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('MWh', 3600000000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('Wh', 3600.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('kBTU', 1055055.85262, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('kJ', 1000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('kWh', 3600000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('therm', 105480400.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('tonrefh', 12660670.8, 0, 'A0E0L2I0M1H0T-2D0'),  -- energy
    ('kWh/ft²', 38750077.500155, 0, 'A0E0L0I0M1H0T-2D0'),  -- energy intensity
    ('kWh/m²', 3600000.0, 0, 'A0E0L0I0M1H0T-2D0'),  -- energy intensity
    ('BTU/lb', 2326.0, 0, 'A0E0L2I0M0H0T-2D0'),  -- enthalpy
    ('J/kg', 1.0, 0, 'A0E0L2I0M0H0T-2D0'),  -- enthalpy
    ('kJ/kg', 1000.0, 0, 'A0E0L2I0M0H0T-2D0'),  -- enthalpy
    ('N', 1.0, 0, 'A0E0L1I0M1H0T-2D0'),  -- force
    ('/h', 0.0002777777777777778, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency
    ('/min', 0.016666666666666666, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency
    ('/s', 1.0, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency
    ('Hz', 1.0, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency
    ('MHz', 1000000.0, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency
    ('kHz', 1000.0, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency
    ('rpm', 0.016666666666666666, 0, 'A0E0L0I0M0H0T-1D0'),  -- frequency (see above)
    ('W/mK', 1.0, 0, 'A0E0L1I0M1H-1T-3D0'),  -- heat transfer
    ('W/m²K', 1.0, 0, 'A0E0L0I0M1H-1T-3D0'),  -- heat transfer
    ('%RH', 0.01, 0, 'A0E0L0I0M0H0T0D1'),  -- humidity
    ('g/kg', 0.001, 0, 'A0E0L0I0M0H0T0D1'),  -- humidity ratio
    ('fc', 10.764, 0, 'A0E0L-2I1M0H0T0D0'),  -- illuminance
    ('lx', 1.0, 0, 'A0E0L-2I1M0H0T0D0'),  -- illuminance
    ('W/ft²', 10.763910416709722, 0, 'A0E0L0I0M1H0T-3D0'),  -- irradiance
    ('W/m²', 1.0, 0, 'A0E0L0I0M1H0T-3D0'),  -- irradiance
    ('cm', 0.01, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('ft', 0.3048, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('in', 0.0254, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('km', 1000.0, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('m', 1.0, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('mm', 0.001, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('µm', 1e-06, 0, 'A0E0L1I0M0H0T0D0'),  -- length
    ('cd/m²', 1.0, 0, 'A0E0L-2I1M0H0T0D0'),  -- light
    ('g', 0.001, 0, 'A0E0L0I0M1H0T0D0'),  -- mass
    ('kg', 1.0, 0, 'A0E0L0I0M1H0T0D0'),  -- mass
    ('lb', 0.45359237, 0, 'A0E0L0I0M1H0T0D0'),  -- mass
    ('mg', 1e-06, 0, 'A0E0L0I0M1H0T0D0'),  -- mass
    ('g/min', 1.6666666666666667e-05, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('g/s', 0.001, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('kg/h', 0.0002777777777777778, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('kg/min', 0.016666666666666666, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('kg/s', 1.0, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('lb/h', 0.00012599788055555556, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('lb/min', 0.007559872833333333, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('lb/s', 0.45359237, 0, 'A0E0L0I0M1H0T-1D0'),  -- mass flow
    ('BTU/h', 0.2930710701722222, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('MW', 1000000.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('W', 1.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('hp', 745.6999, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('kBTU/h', 293.0710701722222, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('kW', 1000.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('mW', 0.001, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('tonref', 3516.853, 0, 'A0E0L2I0M1H0T-3D0'),  -- power
    ('Pa', 1.0, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('bar', 100000.0, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('cmHg', 1333.224, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('cmH₂O', 98.0665, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('hPa', 100.0, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('inHg', 3386.389, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('inH₂O', 249.0889, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('kPa', 1000.0, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('mbar', 100.0, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('mmHg', 133.322387415, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('mmH₂O', 9.80665, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('psi', 6894.757293168362, 0, 'A0E0L-1I0M1H0T-2D0'),  -- pressure
    ('%', 0.01, 0, 'A0E0L0I0M0H0T0D1'),  -- ratio
    ('‰', 0.001, 0, 'A0E0L0I0M0H0T0D1'),  -- ratio
    ('MVARh', 3600000000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- reactive energy
    ('VARh', 3600.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- reactive energy
    ('kVARh', 3600000.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- reactive energy
    ('MVAR', 1000000.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- reactive power
    ('VAR', 1.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- reactive power
    ('kVAR', 1000.0, 0, 'A0E0L2I0M1H0T-3D0'),  -- reactive power
    ('K', 1.0, 0, 'A0E0L0I0M0H1T0D0'),  -- temperature
    ('°C', 1.0, 273.15, 'A0E0L0I0M0H1T0D0'),  -- temperature
    ('°F', 0.5555555555555556, 459.67, 'A0E0L0I0M0H1T0D0'),  -- temperature
    ('K/h', 0.0002777777777777778, 0, 'A0E0L0I0M0H1T-1D0'),  -- temperature rate
    ('K/min', 0.016666666666666666, 0, 'A0E0L0I0M0H1T-1D0'),  -- temperature rate
    ('°C/h', 0.0002777777777777778, 0, 'A0E0L0I0M0H1T-1D0'),  -- temperature rate
    ('°C/min', 0.016666666666666666, 0, 'A0E0L0I0M0H1T-1D0'),  -- temperature rate
    ('°F/h', 0.00015432098765432098, 0, 'A0E0L0I0M0H1T-1D0'),  -- temperature rate
    ('°F/min', 0.009259259259259259, 0, 'A0E0L0I0M0H1T-1D0'),  -- temperature rate
    ('day', 86400.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('h', 3600.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('min', 60.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('mo', 2629800.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('ms', 0.001, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('s', 1.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('wk', 604800.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('yr', 31557600.0, 0, 'A0E0L0I0M0H0T1D0'),  -- time
    ('N·m', 1.0, 0, 'A0E0L2I0M1H0T-2D0'),  -- torque
    ('ft/min', 0.00508, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('ft/s', 0.3048, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('km/h', 0.2777777777777778, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('m/h', 0.0002777777777777778, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('m/min', 0.016666666666666666, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('m/s', 1.0, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('mm/min', 1.6666666666666667e-05, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('mm/s', 0.001, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('mph', 0.44704, 0, 'A0E0L1I0M0H0T-1D0'),  -- velocity
    ('Pa·s', 1.0, 0, 'A0E0L-1I0M1H0T-1D0'),  -- viscosity
    ('L', 0.001, 0, 'A0E0L3I0M0H0T0D0'),  -- volume
    ('ft³', 0.028316846592, 0, 'A0E0L3I0M0H0T0D0'),  -- volume
    ('gal', 0.003785411784, 0, 'A0E0L3I0M0H0T0D0'),  -- volume
    ('galUK', 0.00454609, 0, 'A0E0L3I0M0H0T0D0'),  -- volume
    ('mL', 1e-06, 0, 'A0E0L3I0M0H0T0D0'),  -- volume
    ('m³', 1.0, 0, 'A0E0L3I0M0H0T0D0')   -- volume
) as v(symbol, m, o, d)
where u.symbol = v.symbol;

update unit set to_si = 1, dimension = 'A0E0L0I0M0H1T0D0' where symbol in ('ΔK', 'Δ°C');
update unit set to_si = 0.5555555555555556, dimension = 'A0E0L0I0M0H1T0D0' where symbol = 'Δ°F';

alter table point
    add column adjust_mul   double precision check (adjust_mul <> 0),
    add column adjust_div   double precision check (adjust_div <> 0),
    add column adjust_add   double precision,
    add column convert_from text references unit (symbol) on update cascade;

-- a number as the device sent it -> the finished number
create function point_finished(
    v double precision,
    mul double precision, div double precision, plus double precision,
    from_si double precision, from_offset double precision,
    to_si double precision, to_offset double precision
) returns double precision
language sql immutable as $$
    -- a converted number is kept to twelve figures: (72 + 459.67) * 5/9 -
    -- 273.15 is 22.222222222222285 in binary, and 22.2222222222 is what is meant
    select case when from_si is null or to_si is null then a.v
                when c.v = 0 or c.v is null
                     or c.v in ('Infinity', '-Infinity', 'NaN') then c.v
                else round(c.v::numeric,
                           greatest(0, 11 - floor(log(abs(c.v)::numeric))::int))::double precision
           end
    from (
        select case when mul is null and div is null and plus is null then v
                    else v * coalesce(mul, 1) / coalesce(div, 1) + coalesce(plus, 0) end as v
    ) a
    cross join lateral (select (a.v + from_offset) * from_si / to_si - to_offset as v) c
$$;

alter table operator_edit drop constraint operator_edit_action_check;
alter table operator_edit
    add constraint operator_edit_action_check
    check (action in ('rename', 'move', 'create', 'remove', 'restore', 'link', 'unlink',
                      'set_attribute', 'clear_attribute', 'define_attribute',
                      'bind', 'unbind',
                      'relate', 'unrelate', 'set_class', 'set_location', 'set_unit',
                      'set_identifier',
                      'hide', 'show', 'add_alias', 'remove_alias',
                      'adjust'));

-- Samples already in the analytics store were sent under the setting a point
-- had then. To put them right later, Plenum has to know which setting each
-- stretch of a point's samples was sent under:
--
--   point_value_setting   one row each time a point was published with a
--                         different adjustment: its samples after `from_ts`
--                         were sent under `setting`. 1970-01-01 is "from the
--                         first". A point with no row was never adjusted.
--     setting   {} is "as the device sends it"; otherwise mul, div, add, and
--               conv = [from to_si, from offset, to to_si, to offset]
--   point_history_correction   one row each time a person had a point's
--                         earlier samples rewritten to its present setting.
--                         Never deleted: undo keeps the record.
--     stamp     the `sent_at` its rewritten rows carry in the store
--     was       the point_value_setting rows as they were before, to go back to
create table point_value_setting (
    point_id  uuid not null,
    from_ts   timestamp not null,          -- UTC
    setting   jsonb not null,
    unit      text,
    words     text,                        -- "divided by 10, °F to °C"; null: as the device sends it
    primary key (point_id, from_ts)
);

create table point_history_correction (
    id           uuid primary key default gen_random_uuid(),
    point_id     uuid not null,            -- no foreign key: the record outlives the point
    building_id  uuid not null,
    since_ts     timestamp not null,       -- samples from here (UTC) ...
    through_ts   timestamp not null,       -- ... up to here were rewritten
    samples      integer not null default 0,
    stamp        timestamptz not null,
    undo_stamp   timestamptz,
    setting      jsonb not null,           -- what they were rewritten to
    words        text,
    was          jsonb not null,
    state        text not null default 'writing'
                 check (state in ('writing', 'done', 'undoing', 'undone', 'failed')),
    error        text,
    made_by      text,
    made_at      timestamptz not null default now(),
    undone_by    text,
    undone_at    timestamptz
);
create index point_history_correction_point_idx on point_history_correction (point_id, made_at desc);

-- `sample` as 0050 left it, with the finished number
create or replace view sample as
select
    p.id                                  as point_id,
    (d.ts at time zone 'UTC')             as ts,
    case when p.kind <> 'bool' and jsonb_typeof(v.j) = 'number'
         then point_finished(
                (case when m.words is not null
                      then modbus_m10k((v.j #>> '{}')::numeric, m.words)::double precision
                      else (v.j #>> '{}')::double precision end) * s.scale,
                p.adjust_mul, p.adjust_div, p.adjust_add,
                fu.to_si, fu.si_offset, tu.to_si, tu.si_offset) end           as value_num,
    case when jsonb_typeof(v.j) = 'boolean' then (v.j #>> '{}')::boolean
         when p.kind = 'bool' and jsonb_typeof(v.j) = 'number' then (v.j #>> '{}')::double precision <> 0
         when p.kind = 'bool' and jsonb_typeof(v.j) = 'string'
              then lower(v.j #>> '{}') in ('true', 'active', 'on', '1') end            as value_bool,
    case when p.kind <> 'bool' and jsonb_typeof(v.j) = 'string' then (v.j #>> '{}') end as value_text,
    d.value_string                        as raw,
    coalesce(btrim(f.slots[1]) <> '', f.clear)  as in_alarm,
    coalesce(btrim(f.slots[2]) <> '', f.clear)  as fault,
    coalesce(btrim(f.slots[3]) <> '', f.clear)  as overridden,
    coalesce(btrim(f.slots[4]) <> '', f.clear)  as out_of_service,
    d.ts                                  as ts_stored
from volttron.data d
join volttron.topics t on t.topic_id = d.topic_id
join point p on p.topic = t.topic_name
left join connection_point cp on cp.id = p.connection_point_id
left join connection k on k.id = cp.connection_id
left join unit fu on fu.symbol = p.convert_from
left join unit tu on tu.symbol = p.unit and p.convert_from is not null
left join volttron.topics ft on ft.topic_name = p.topic || '.statusFlags'
left join volttron.data fd on fd.topic_id = ft.topic_id and fd.ts = d.ts
cross join lateral (
    select case when pg_input_is_valid(d.value_string, 'jsonb')
                then d.value_string::jsonb end as j
) v
cross join lateral (
    select case when k.kind = 'modbus'
                 and jsonb_typeof(cp.attributes #> '{modbus,scale}') = 'number'
                then (cp.attributes #>> '{modbus,scale}')::double precision
                else 1 end as scale
) s
cross join lateral (
    select case when k.kind = 'modbus' then
                case cp.attributes #>> '{modbus,data_type}'
                     when 'int32m10k' then 2
                     when 'int64m10k' then 4 end
           end as words
) m
cross join lateral (
    select
        case when fd.value_string is not null and pg_input_is_valid(fd.value_string, 'jsonb')
             then string_to_array(btrim(fd.value_string::jsonb #>> '{}', '[] '), ',') end as slots,
        -- no companion row: all clear where the driver reports flags, unknown elsewhere
        case when fd.value_string is null and k.kind = 'distech-rest' then false end     as clear
) f;
