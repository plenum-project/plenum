# Design facts

How an equipment was meant to run: its design capacity, its design flow,
its motor's power. Plenum has a standard set for each type of equipment
(0.49.0), so the same fact has the same key at every site and a tool that
reads one Plenum can read another.

- **A fact belongs to a type.** It is a field of every equipment of the
  classes listed, and of every class under them: a chilled water pump takes
  a pump's.
- **Empty is fine.** A fact nobody recorded has no value and publishes no
  row. Plenum never makes one up.
- **Each has a unit**, the one a value is in when none is given. A value
  may be recorded in another unit of the same kind (kW for tons, L/s for
  cfm, kPa for feet of water) and the unit is kept with the value. A unit
  of another kind is refused. Plenum does not convert between units.
- **Design or nameplate.** A `design_` fact is what is expected in normal
  operation at design conditions (ASHRAE 223's *nominal* aspect). A
  `rated_` fact and `motor_power` are the maker's nameplate (223's *rated*
  aspect).
- A site adds facts of its own for anything not here (Mechanical, **Add a
  fact…**; `define_attribute`).

## Recording them

- One at a time: Mechanical, select the equipment, **Design** under Facts;
  or `set_attribute(target, key, value[, unit])`; or
  `plenum edit set TARGET KEY VALUE [--unit U] --commit`.
- A whole design schedule: an equipment table, one row per equipment, a
  column per fact headed with its key or its name, and the document as the
  table's `source` (`import_equipment`). A header may end with its unit in
  brackets: `Design airflow (L/s)`.
- `attribute_defs('<class>')` lists the facts of one class with their
  units, quantity kinds and aspects.

## Reading them

- **The data foundation:** table `attribute`, joined to `equipment` on
  `entity_id = equipment_id`: `key`, `label`, `value_number`, `unit`
  ([`publish.md`](publish.md)).
- **ASHRAE 223:** each is an `s223:QuantifiableProperty` of the equipment,
  with `s223:hasValue`, `qudt:hasUnit`, `qudt:hasQuantityKind` and
  `s223:hasAspect`. Its IRI is the equipment's followed by `/` and the
  key. A ratio such as a COP is written with `unit:UNITLESS`, since 223
  wants a unit on every value ([`ashrae-223.md`](ashrae-223.md)).
- **An assistant:** the `equipment` tool returns an equipment's facts.

Where Brick names the property, the key records it:
`design_cooling_capacity` is `brick:coolingCapacity`, `rated_power_input`
is `brick:ratedPowerInput`, `rated_voltage` is `brick:ratedVoltageInput`,
`rated_current` is `brick:ratedCurrentInput`. The Brick export does not
write them yet.

## The facts

The quantity kind is QUDT's (`http://qudt.org/vocab/quantitykind/…`).

### Capacity

| Key | Name | Unit | Type of equipment | Quantity kind | Aspects |
|---|---|---|---|---|---|
| `design_cooling_capacity` | Design cooling capacity | tonref | Chiller, Cooling Coil, Air Handling Unit, Rooftop Unit, Fan Coil Unit, Packaged Heat Pump, Heat Pump Condensing Unit, Computer Room Air Conditioning, Computer Room Air Handler | HeatFlowRate | Nominal |
| `design_heating_capacity` | Design heating capacity | kBTU/h | Boiler, Heating Coil, Air Handling Unit, Rooftop Unit, Terminal Unit, Packaged Heat Pump, Heat Pump Condensing Unit, Water Heater, Radiator, Space Heater | HeatFlowRate | Nominal |
| `design_heat_rejection_capacity` | Design heat rejection capacity | tonref | Cooling Tower, Dry Cooler | HeatFlowRate | Nominal |
| `design_heat_transfer_capacity` | Design heat transfer capacity | kBTU/h | Heat Exchanger (not Coil) | HeatFlowRate | Nominal |
| `design_humidification_capacity` | Design humidification capacity | lb/h | Humidifier | MassFlowRate | Nominal |
| `storage_volume` | Storage volume | gal | Tank, Water Heater (not Boiler) | Volume | Nominal |

### Efficiency

| Key | Name | Unit | Type of equipment | Quantity kind | Aspects |
|---|---|---|---|---|---|
| `design_cop` | Design COP (cooling) | none | Chiller, Packaged Heat Pump, Heat Pump Condensing Unit | CoefficientOfPerformance | Nominal |
| `design_heating_cop` | Design COP (heating) | none | Packaged Heat Pump, Heat Pump Condensing Unit | CoefficientOfPerformance | Nominal |
| `design_kw_per_ton` | Design kW per ton | kW/ton | Chiller | none | Nominal |
| `design_efficiency` | Design efficiency | % | Boiler, Water Heater, Pump, Fan, Motor (not Variable Frequency Drive) | Efficiency | Nominal |
| `design_effectiveness` | Design effectiveness | % | Heat Exchanger, Heat Wheel (not Coil) | Efficiency | Nominal |

### Air

| Key | Name | Unit | Type of equipment | Quantity kind | Aspects |
|---|---|---|---|---|---|
| `design_airflow` | Design airflow | cfm | Fan, Air Handling Unit, Rooftop Unit, Coil, Fan Coil Unit, Heat Wheel, Computer Room Air Conditioning, Computer Room Air Handler | VolumeFlowRate | Nominal |
| `design_minimum_outside_airflow` | Design minimum outside airflow | cfm | Air Handling Unit, Rooftop Unit | VolumeFlowRate | Nominal, Minimum |
| `design_cooling_maximum_airflow` | Design cooling maximum airflow | cfm | Terminal Unit | VolumeFlowRate | Nominal, Maximum |
| `design_minimum_airflow` | Design minimum airflow | cfm | Terminal Unit | VolumeFlowRate | Nominal, Minimum |
| `design_heating_maximum_airflow` | Design heating maximum airflow | cfm | Terminal Unit | VolumeFlowRate | Nominal, Maximum |
| `design_static_pressure` | Design static pressure | inH₂O | Fan, Air Handling Unit, Rooftop Unit | Pressure | Nominal |
| `design_supply_air_temperature` | Design supply air temperature | °F | Air Handling Unit, Rooftop Unit | Temperature | Nominal |
| `design_entering_air_temperature` | Design entering air temperature | °F | Coil | Temperature | Nominal |
| `design_leaving_air_temperature` | Design leaving air temperature | °F | Coil | Temperature | Nominal |
| `design_air_pressure_drop` | Design air pressure drop | inH₂O | Coil, Filter | Pressure | Nominal |

### Water

| Key | Name | Unit | Type of equipment | Quantity kind | Aspects |
|---|---|---|---|---|---|
| `design_flow` | Design flow | gal/min | Pump | VolumeFlowRate | Nominal |
| `design_head` | Design head | ftH₂O | Pump | Pressure | Nominal |
| `design_water_flow` | Design water flow | gal/min | Coil, Boiler | VolumeFlowRate | Nominal |
| `design_entering_water_temperature` | Design entering water temperature | °F | Coil | Temperature | Nominal |
| `design_leaving_water_temperature` | Design leaving water temperature | °F | Coil | Temperature | Nominal |
| `design_water_pressure_drop` | Design water pressure drop | ftH₂O | Coil, Boiler | Pressure | Nominal |
| `design_chilled_water_flow` | Design chilled water flow | gal/min | Chiller | VolumeFlowRate | Nominal |
| `design_chilled_water_supply_temperature` | Design chilled water supply temperature | °F | Chiller | Temperature | Nominal |
| `design_chilled_water_return_temperature` | Design chilled water return temperature | °F | Chiller | Temperature | Nominal |
| `design_condenser_water_flow` | Design condenser water flow | gal/min | Chiller, Cooling Tower | VolumeFlowRate | Nominal |
| `design_condenser_water_supply_temperature` | Design condenser water supply temperature | °F | Chiller, Cooling Tower | Temperature | Nominal |
| `design_condenser_water_return_temperature` | Design condenser water return temperature | °F | Chiller, Cooling Tower | Temperature | Nominal |
| `design_wet_bulb_temperature` | Design wet bulb temperature | °F | Cooling Tower | Temperature | Nominal |
| `design_hot_water_supply_temperature` | Design hot water supply temperature | °F | Boiler | Temperature | Nominal |
| `design_hot_water_return_temperature` | Design hot water return temperature | °F | Boiler | Temperature | Nominal |

### A heat exchanger's two sides

| Key | Name | Unit | Type of equipment | Quantity kind | Aspects |
|---|---|---|---|---|---|
| `design_source_flow` | Design source side flow | gal/min | Heat Exchanger (not Coil) | VolumeFlowRate | Nominal |
| `design_source_entering_temperature` | Design source side entering temperature | °F | Heat Exchanger (not Coil) | Temperature | Nominal |
| `design_source_leaving_temperature` | Design source side leaving temperature | °F | Heat Exchanger (not Coil) | Temperature | Nominal |
| `design_load_flow` | Design load side flow | gal/min | Heat Exchanger (not Coil) | VolumeFlowRate | Nominal |
| `design_load_entering_temperature` | Design load side entering temperature | °F | Heat Exchanger (not Coil) | Temperature | Nominal |
| `design_load_leaving_temperature` | Design load side leaving temperature | °F | Heat Exchanger (not Coil) | Temperature | Nominal |

### Nameplate

| Key | Name | Unit | Type of equipment | Quantity kind | Aspects |
|---|---|---|---|---|---|
| `motor_power` | Motor power | hp | Motor, Fan, Pump, Cooling Tower, Compressor | Power | Rated |
| `design_speed` | Design speed | rpm | Motor, Fan, Pump (not Variable Frequency Drive) | AngularVelocity | Nominal |
| `rated_power_input` | Rated power input | kW | Chiller, Boiler, Packaged Heat Pump, Heat Pump Condensing Unit, Compressor, Variable Frequency Drive, Humidifier, Water Heater | ElectricPower | Rated |
| `rated_voltage` | Rated voltage | V | Motor, Variable Frequency Drive, Chiller, Transformer | Voltage | Rated |
| `rated_current` | Rated current | A | Motor, Variable Frequency Drive, Chiller | ElectricCurrent | Rated |
| `rated_apparent_power` | Rated apparent power | kVA | Transformer | ApparentPower | Rated |

Notes:

- `tonref` is a ton of refrigeration (a design fact reads `ton` and `tons` as it);
  `kBTU/h` is a thousand BTU per hour (`MBH`); `ftH₂O` is a foot of water
  (`ft wc`, `ft head`).
- Condenser water supply is the water a tower sends to the condenser;
  return is what comes back to the tower.
- A heat exchanger's source side gives the heat or the cooling; its load
  side takes it.
- COP is a ratio and has no unit. A chiller's efficiency may be recorded as
  a COP, as kW per ton, or both.

## What is not here

Performance curves, control sequences, and the geometry, envelope and
internal loads an energy model needs. Plenum does not hold them.
