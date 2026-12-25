-- 0092_design_facts
--
-- 0.49.0: a standard set of design facts for equipment (decisions.md
-- 2026-12-24).
--
-- Until now an equipment's standard facts were the asset's (0044): who made
-- it, its model, its tag. How it was meant to run (its design capacity, its
-- design flow, its motor's power) was left for each site to define, so two
-- sites named the same number two ways and a tool that reads a Plenum could
-- rely on neither. This seeds one name for each, per type of equipment, so a
-- design tool, a simulation or an analysis finds a chiller's design capacity
-- under the same key at every site. A field left empty costs nothing.
--
-- The rule of 0009 holds: a Brick property when one exists (cooling
-- capacity, rated power, voltage and current input). ASHRAE 223 has no named
-- property for any of these: it says them as a property with a quantity kind
-- and an aspect, so each key records both, and the 223 export writes them
-- that way.
--
--   quantity_kind  the QUDT quantity kind the number is (a heat flow rate, a
--                  volume flow rate, a pressure), as its IRI
--   aspects        what 223 calls the value's aspects, by local name:
--                  Nominal (what is expected in normal operation: a design
--                  value), Rated (the maker's limit: a nameplate value),
--                  Maximum, Minimum
--   not_for        classes it is not a field of although a class above them
--                  is listed: Brick makes a coil a heat exchanger and a
--                  boiler a water heater, and a coil has no source side
--
-- The unit on a definition is the one the field is in when none is given. A
-- value may be recorded in another unit of the same kind (kW for tons, L/s
-- for cfm): the unit is kept with the value. One of a different kind is
-- refused (ops/attributes.py).
--
-- A class this site's Brick does not have is harmless here: no equipment is
-- of it. Short and long names of one class (AHU, Air_Handling_Unit) are both
-- listed, whichever the loaded Brick keeps.
--
-- A site that already defined one of these keys keeps its label, its
-- datatype and its unit; the key becomes a standard one, gains the classes
-- listed here, and its values stay as they are.

set search_path = plenum, public;

alter table attribute_def
    add column quantity_kind text,              -- QUDT quantity kind IRI, for a number that has one
    add column aspects text[] not null default '{}',  -- ASHRAE 223 aspects, by local name
    add column not_for text[] not null default '{}';  -- classes under applies_to it is not a field of

-- units a design schedule is written in that the list did not have
insert into unit (symbol, name, quantity, qudt_iri) values
    ('ftH₂O', 'foot of water', 'pressure', 'http://qudt.org/vocab/unit/FT_H2O'),
    ('mH₂O', 'meter of water', 'pressure', 'http://qudt.org/vocab/unit/M_H2O'),
    ('kW/ton', 'kilowatt per ton of refrigeration', 'power per cooling', 'http://qudt.org/vocab/unit/KiloW-PER-TON_FG')
on conflict do nothing;

insert into unit_alias (key, symbol)
select unit_key(k), s from (values
    ('ftH₂O', 'ftH₂O'), ('ftH2O', 'ftH₂O'), ('ft wc', 'ftH₂O'), ('ft wg', 'ftH₂O'),
    ('ft hd', 'ftH₂O'), ('ft head', 'ftH₂O'), ('feet of head', 'ftH₂O'),
    ('feet of water', 'ftH₂O'), ('foot of water', 'ftH₂O'),
    ('mH₂O', 'mH₂O'), ('mH2O', 'mH₂O'), ('m wc', 'mH₂O'), ('m head', 'mH₂O'),
    ('meters of water', 'mH₂O'), ('meter of water', 'mH₂O'),
    ('kW/ton', 'kW/ton'), ('kW/TR', 'kW/ton'), ('kW per ton', 'kW/ton'),
    ('kilowatts per ton', 'kW/ton'),
    -- not `ton` or `tons`: to a BACnet device a ton is a mass. A design fact that is a
    -- power reads them as tons of refrigeration itself (ops/attributes.py)
    ('MBH', 'kBTU/h'), ('hp', 'hp'), ('bhp', 'hp')
) as a(k, s)
where exists (select 1 from unit u where u.symbol = a.s)
on conflict (key) do nothing;

with fact (key, label, unit, applies_to, brick_property, kind, aspects, ordinal) as (values
  -- what it can do
  ('design_cooling_capacity', 'Design cooling capacity', 'tonref',
   '{brick:Chiller,brick:Cooling_Coil,brick:Air_Handling_Unit,brick:AHU,brick:Rooftop_Unit,brick:RTU,brick:Fan_Coil_Unit,brick:FCU,brick:Heat_Pump,brick:Packaged_Heat_Pump,brick:Heat_Pump_Condensing_Unit,brick:Computer_Room_Air_Conditioning,brick:CRAC,brick:Computer_Room_Air_Handler,brick:CRAH}',
   'https://brickschema.org/schema/Brick#coolingCapacity', 'HeatFlowRate', '{Nominal}', 10),
  ('design_heating_capacity', 'Design heating capacity', 'kBTU/h',
   '{brick:Boiler,brick:Heating_Coil,brick:Air_Handling_Unit,brick:AHU,brick:Rooftop_Unit,brick:RTU,brick:Terminal_Unit,brick:Heat_Pump,brick:Packaged_Heat_Pump,brick:Heat_Pump_Condensing_Unit,brick:Water_Heater,brick:Radiator,brick:Space_Heater}',
   null, 'HeatFlowRate', '{Nominal}', 11),
  ('design_heat_rejection_capacity', 'Design heat rejection capacity', 'tonref',
   '{brick:Cooling_Tower,brick:Dry_Cooler}', null, 'HeatFlowRate', '{Nominal}', 12),
  ('design_heat_transfer_capacity', 'Design heat transfer capacity', 'kBTU/h',
   '{brick:Heat_Exchanger}', null, 'HeatFlowRate', '{Nominal}', 13),
  ('design_humidification_capacity', 'Design humidification capacity', 'lb/h',
   '{brick:Humidifier}', null, 'MassFlowRate', '{Nominal}', 14),
  ('storage_volume', 'Storage volume', 'gal',
   '{brick:Tank,brick:Water_Heater}', null, 'Volume', '{Nominal}', 15),
  -- how well
  ('design_cop', 'Design COP (cooling)', null,
   '{brick:Chiller,brick:Heat_Pump,brick:Packaged_Heat_Pump,brick:Heat_Pump_Condensing_Unit}',
   null, 'CoefficientOfPerformance', '{Nominal}', 20),
  ('design_heating_cop', 'Design COP (heating)', null,
   '{brick:Heat_Pump,brick:Packaged_Heat_Pump,brick:Heat_Pump_Condensing_Unit}',
   null, 'CoefficientOfPerformance', '{Nominal}', 21),
  ('design_kw_per_ton', 'Design kW per ton', 'kW/ton',
   '{brick:Chiller}', null, null, '{Nominal}', 22),
  ('design_efficiency', 'Design efficiency', '%',
   '{brick:Boiler,brick:Water_Heater,brick:Pump,brick:Fan,brick:Motor}',
   null, 'Efficiency', '{Nominal}', 23),
  ('design_effectiveness', 'Design effectiveness', '%',
   '{brick:Heat_Exchanger,brick:Heat_Wheel}', null, 'Efficiency', '{Nominal}', 24),
  -- air
  ('design_airflow', 'Design airflow', 'cfm',
   '{brick:Fan,brick:Air_Handling_Unit,brick:AHU,brick:Rooftop_Unit,brick:RTU,brick:Coil,brick:Fan_Coil_Unit,brick:FCU,brick:Heat_Wheel,brick:Computer_Room_Air_Conditioning,brick:CRAC,brick:Computer_Room_Air_Handler,brick:CRAH}',
   null, 'VolumeFlowRate', '{Nominal}', 30),
  ('design_minimum_outside_airflow', 'Design minimum outside airflow', 'cfm',
   '{brick:Air_Handling_Unit,brick:AHU,brick:Rooftop_Unit,brick:RTU}',
   null, 'VolumeFlowRate', '{Nominal,Minimum}', 31),
  ('design_cooling_maximum_airflow', 'Design cooling maximum airflow', 'cfm',
   '{brick:Terminal_Unit}', null, 'VolumeFlowRate', '{Nominal,Maximum}', 32),
  ('design_minimum_airflow', 'Design minimum airflow', 'cfm',
   '{brick:Terminal_Unit}', null, 'VolumeFlowRate', '{Nominal,Minimum}', 33),
  ('design_heating_maximum_airflow', 'Design heating maximum airflow', 'cfm',
   '{brick:Terminal_Unit}', null, 'VolumeFlowRate', '{Nominal,Maximum}', 34),
  ('design_static_pressure', 'Design static pressure', 'inH₂O',
   '{brick:Fan,brick:Air_Handling_Unit,brick:AHU,brick:Rooftop_Unit,brick:RTU}',
   null, 'Pressure', '{Nominal}', 35),
  ('design_supply_air_temperature', 'Design supply air temperature', '°F',
   '{brick:Air_Handling_Unit,brick:AHU,brick:Rooftop_Unit,brick:RTU}',
   null, 'Temperature', '{Nominal}', 36),
  ('design_entering_air_temperature', 'Design entering air temperature', '°F',
   '{brick:Coil}', null, 'Temperature', '{Nominal}', 37),
  ('design_leaving_air_temperature', 'Design leaving air temperature', '°F',
   '{brick:Coil}', null, 'Temperature', '{Nominal}', 38),
  ('design_air_pressure_drop', 'Design air pressure drop', 'inH₂O',
   '{brick:Coil,brick:Filter}', null, 'Pressure', '{Nominal}', 39),
  -- water
  ('design_flow', 'Design flow', 'gal/min',
   '{brick:Pump}', null, 'VolumeFlowRate', '{Nominal}', 40),
  ('design_head', 'Design head', 'ftH₂O',
   '{brick:Pump}', null, 'Pressure', '{Nominal}', 41),
  ('design_water_flow', 'Design water flow', 'gal/min',
   '{brick:Coil,brick:Boiler}', null, 'VolumeFlowRate', '{Nominal}', 42),
  ('design_entering_water_temperature', 'Design entering water temperature', '°F',
   '{brick:Coil}', null, 'Temperature', '{Nominal}', 43),
  ('design_leaving_water_temperature', 'Design leaving water temperature', '°F',
   '{brick:Coil}', null, 'Temperature', '{Nominal}', 44),
  ('design_water_pressure_drop', 'Design water pressure drop', 'ftH₂O',
   '{brick:Coil,brick:Boiler}', null, 'Pressure', '{Nominal}', 45),
  ('design_chilled_water_flow', 'Design chilled water flow', 'gal/min',
   '{brick:Chiller}', null, 'VolumeFlowRate', '{Nominal}', 50),
  ('design_chilled_water_supply_temperature', 'Design chilled water supply temperature', '°F',
   '{brick:Chiller}', null, 'Temperature', '{Nominal}', 51),
  ('design_chilled_water_return_temperature', 'Design chilled water return temperature', '°F',
   '{brick:Chiller}', null, 'Temperature', '{Nominal}', 52),
  ('design_condenser_water_flow', 'Design condenser water flow', 'gal/min',
   '{brick:Chiller,brick:Cooling_Tower}', null, 'VolumeFlowRate', '{Nominal}', 53),
  -- supply is the water the tower sends to the condenser; return is what comes back to it
  ('design_condenser_water_supply_temperature', 'Design condenser water supply temperature', '°F',
   '{brick:Chiller,brick:Cooling_Tower}', null, 'Temperature', '{Nominal}', 54),
  ('design_condenser_water_return_temperature', 'Design condenser water return temperature', '°F',
   '{brick:Chiller,brick:Cooling_Tower}', null, 'Temperature', '{Nominal}', 55),
  ('design_wet_bulb_temperature', 'Design wet bulb temperature', '°F',
   '{brick:Cooling_Tower}', null, 'Temperature', '{Nominal}', 56),
  ('design_hot_water_supply_temperature', 'Design hot water supply temperature', '°F',
   '{brick:Boiler}', null, 'Temperature', '{Nominal}', 57),
  ('design_hot_water_return_temperature', 'Design hot water return temperature', '°F',
   '{brick:Boiler}', null, 'Temperature', '{Nominal}', 58),
  -- a heat exchanger's two sides: the source side gives the heat or the cooling, the load side takes it
  ('design_source_flow', 'Design source side flow', 'gal/min',
   '{brick:Heat_Exchanger}', null, 'VolumeFlowRate', '{Nominal}', 60),
  ('design_source_entering_temperature', 'Design source side entering temperature', '°F',
   '{brick:Heat_Exchanger}', null, 'Temperature', '{Nominal}', 61),
  ('design_source_leaving_temperature', 'Design source side leaving temperature', '°F',
   '{brick:Heat_Exchanger}', null, 'Temperature', '{Nominal}', 62),
  ('design_load_flow', 'Design load side flow', 'gal/min',
   '{brick:Heat_Exchanger}', null, 'VolumeFlowRate', '{Nominal}', 63),
  ('design_load_entering_temperature', 'Design load side entering temperature', '°F',
   '{brick:Heat_Exchanger}', null, 'Temperature', '{Nominal}', 64),
  ('design_load_leaving_temperature', 'Design load side leaving temperature', '°F',
   '{brick:Heat_Exchanger}', null, 'Temperature', '{Nominal}', 65),
  -- the nameplate
  ('motor_power', 'Motor power', 'hp',
   '{brick:Motor,brick:Fan,brick:Pump,brick:Cooling_Tower,brick:Compressor}',
   null, 'Power', '{Rated}', 70),
  ('design_speed', 'Design speed', 'rpm',
   '{brick:Motor,brick:Fan,brick:Pump}', null, 'AngularVelocity', '{Nominal}', 71),
  ('rated_power_input', 'Rated power input', 'kW',
   '{brick:Chiller,brick:Boiler,brick:Heat_Pump,brick:Packaged_Heat_Pump,brick:Heat_Pump_Condensing_Unit,brick:Compressor,brick:Variable_Frequency_Drive,brick:VFD,brick:Humidifier,brick:Water_Heater}',
   'https://brickschema.org/schema/Brick#ratedPowerInput', 'ElectricPower', '{Rated}', 72),
  ('rated_voltage', 'Rated voltage', 'V',
   '{brick:Motor,brick:Variable_Frequency_Drive,brick:VFD,brick:Chiller,brick:Transformer}',
   'https://brickschema.org/schema/Brick#ratedVoltageInput', 'Voltage', '{Rated}', 73),
  ('rated_current', 'Rated current', 'A',
   '{brick:Motor,brick:Variable_Frequency_Drive,brick:VFD,brick:Chiller}',
   'https://brickschema.org/schema/Brick#ratedCurrentInput', 'ElectricCurrent', '{Rated}', 74),
  ('rated_apparent_power', 'Rated apparent power', 'kVA',
   '{brick:Transformer}', null, 'ApparentPower', '{Rated}', 75)
)
insert into attribute_def
    (key, label, datatype, unit, applies_to, brick_property, quantity_kind, aspects,
     grp, ordinal, origin, not_for)
select key, label, 'number', unit, applies_to::text[], brick_property,
       'http://qudt.org/vocab/quantitykind/' || kind, aspects::text[], 'design', ordinal, 'plenum',
       case
           when key like 'design\_source\_%' or key like 'design\_load\_%'
                or key in ('design_heat_transfer_capacity', 'design_effectiveness')
               then '{brick:Coil}'
           when key = 'storage_volume' then '{brick:Boiler}'
           when key in ('design_speed', 'design_efficiency')
               then '{brick:Variable_Frequency_Drive,brick:VFD}'
           else '{}'
       end::text[]
from fact
on conflict (key) do update set
    not_for = excluded.not_for,
    applies_to = array(
        select distinct c from unnest(attribute_def.applies_to || excluded.applies_to) as c order by c
    ),
    unit = coalesce(attribute_def.unit, excluded.unit),
    brick_property = excluded.brick_property,
    quantity_kind = excluded.quantity_kind,
    aspects = excluded.aspects,
    grp = excluded.grp,
    ordinal = excluded.ordinal,
    origin = 'plenum';
