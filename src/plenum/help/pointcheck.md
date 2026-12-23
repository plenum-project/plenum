# Point check

**Point check** lists what wants a person on the points of the building chosen at the top of the page (or every building), once they are integrated. Each line says what is wrong in a sentence and asks the fix, with Plenum's suggestion already chosen. One click fixes it, and **Undo** in the bar above the list takes back the last thing done. **Check again** reads the list once more.

The buttons at the top show one kind at a time, with how many there are: **All**, **Wrong type**, **Setpoint not matched** and **No unit**.

## Wrong type

A point whose type says less than its names do, or says something else. The Model check asks whether each type is one Brick has; it does not ask whether it says as much as the point's own names, so a reheat valve's command bound to the VAV box as a plain Valve Position Command passes, and a fault rule that must tell a heating valve from a cooling valve cannot use it. Two cases:

- *Valve Position Command on VAV-3 is a valve's point, but VAV-3 is not a valve. Put it on a Reheat Valve that is part of VAV-3?* Brick says what a valve controls on the valve itself. **Change** makes the part when VAV-3 has none of that name and puts the point on it; the point keeps its id, its binding and its history. When the names do not say which valve, the line says so and **Pick one** chooses the kind of valve.
- *Zone Air Temperature Sensor on VAV-3 is set as a Zone Air Temperature Sensor, but its name on the device (ZN-FLOW) reads like flow.* The device's name says one kind of quantity and the type another. **Pick one** chooses the type it really is, and **Change** sets it.

**Pick another** chooses a different fix than the one suggested. **Leave it** says the point is right as it is: it is not listed again.

## Setpoint not matched

A loop's pumps often hold a differential pressure at two or three remote sensors, each with its own setpoint, and Brick puts them all on the loop and stops: nothing says setpoint 1A is for sensor 1A. ASHRAE 223 says it with *has setpoint*, and Plenum keeps the same match between two points: this sensor, held to that setpoint. A setpoint is for one sensor; a sensor can have several (a zone temperature has a heating and a cooling setpoint).

A setpoint is listed when no match says which sensor it is for and more than one of its owner's sensors fits it equally well. A setpoint that one sensor fits best is not listed: that pair is clear.

- *Differential Pressure Setpoint 1A on AHU-1 is not matched to a sensor. Match it to Differential Pressure Sensor 1A?* **Match** matches it to the suggested sensor. **Pick another** chooses another of the sensors it could be for.
- A sensor is suggested when the names pair them (the same qualifier after the type, 1A and 1A). A zone's temperature setpoint is never offered a discharge or supply air temperature sensor; when its owner, or the spaces it feeds, has exactly one zone air temperature sensor, that one is suggested. This goes by the points' Brick types, not their names.
- Tick several setpoints and click **Match N ticked**, or **Match every suggested one** for every line that has a suggestion. **Undo** takes them all back.

**Matched**, at the top right, lists the matches made. **Unmatch** takes one away; both points stay. A match reaches the data foundation at the building's next publish of point data: the setpoint's row in `point` carries `setpoint_for_id` and `setpoint_for_name`, and the ASHRAE 223 export writes it as `s223:hasSetpoint`.

## No unit

*Fan Speed on AHU-1 has no unit. Set it to %?* A number point with no unit. The unit box beside the line has Plenum's suggestion in it when there is one, and **Set** sets it. A unit is a label: nothing is converted. A unit is suggested only from what the model already says: the unit the other points of the same type on the same kind of equipment carry, or else the unit the other points of the same quantity carry (a temperature, a flow), and only when nearly all of them agree. Otherwise the box is empty: choose one.

A point whose data is already going to the store is held when its unit is set, until the building's points are published again (Publish); the line says so.

Some points rightly have no unit: a heating or cooling request, a count. **It has none** says so: the point is not listed again and is not counted under **No unit**. Nothing is sent to the store for this, and the point is not held. Plenum does not ask at all for a type that is a count by the Brick ontology (an occupancy count, a cycle count) or that was added saying it has none; the list says how many such points it left out.

## Many alike

Lines that are the same case, the same point on boxes of the same kind with the same suggestion, are one line: *and 107 more like it*. **Show them** lists each with its own buttons; the buttons on the line fix them all at once: **Change all N like this**, **Match all N like this**, **Set all N like this**, **They have none**, **Leave all N like this**.

## Left as it is

**Left as it is**, at the top right, lists the points someone left as they are and those someone said have no unit. **Ask again** puts one back on the list.

An assistant reads the same list with `needs_attention`, answers "it has none" with `set_points` (`no_unit: true`), and uses `too_general`, `move_points`, `setpoints_to_link`, `link_setpoints`, `setpoint_links` and `unlink_setpoint` for the rest. The command line is `plenum points attention`, `plenum points set ID… --has-no-unit --commit`, `plenum setpoints list`, `plenum setpoints link "<setpoint>" --sensor "<sensor>" --commit` and `plenum setpoints unlink "<setpoint>" --commit`.

## Where it was

From 0.45.3 to 0.46.0 this list was Needs attention, above the Points table of Data integration. A link from then opens this page.
