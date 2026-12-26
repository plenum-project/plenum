# Utilities

This is where you build the utility meters: which meter is under which, and what each one measures. You build it on the diagram.

## What is on the screen

- **Building**, beside the screen's name: which building's meters are shown. Everything on the screen is that building's. *All buildings* shows every meter.
- The diagram, on the left. A box with square corners is a meter. A box with round corners is something a meter measures.
- The detail of the meter you have selected, on the right.

## What the diagram shows

- A solid arrow goes from a meter to a meter under it, its submeter. One main meter that splits into two is one box with two solid arrows.
- A dashed arrow goes from a meter to what it measures: an equipment such as a chiller plant, a space, a loop or system, or a custom item.
- A box is as wide as its text, so a long name or meter ID is not cut off.
- A meter with a dashed border is a virtual meter.
- The list at the top left starts at **All utilities**: every meter is drawn and every line is gray. Choose one utility to draw only its meters, with lines in that utility's color.
- Click a meter to select it. Click it again, or click the background, to clear the selection. Drag the background to move, scroll to zoom.

## Add a meter

1. Click **Add meter**. The form starts empty: the meter you had selected is put aside, not copied.
2. Type its name.
3. Choose its type. Type a few letters, "elec" or "chilled", and pick from the list.
4. Choose the building it is in, then click **Add**. The new meter is placed in the middle of what you are looking at, and is selected.

**Cancel** goes back to the meter you had selected.

The list of types is Brick's, plus nine Brick does not have. Seven are water meters by what the water is for: Irrigation, Domestic, Fire, Reclaimed and Makeup Water Meter, and Heating Hot Water and Domestic Hot Water Meter; each counts as a water meter. Two are for steam: Steam Meter, and Building Steam Meter for the meter a building's steam total is read from. Each is marked as an addition to Brick.

If the kind of meter you need is still not in the list (compressed air, for example), click **New kind of meter…**, type its name, choose what it is a kind of, and click **Add kind**. It is then in the list for every meter.

**Duplicate** makes a second meter like the selected one: the same type and building, under the same meter, measuring the same things. Its name is the first one's with the number at the end raised (EM-1 gives EM-2). Meter ID, utility account and Historian ID are left empty; fill them in on the new meter.

**Rename**, **Change type** and **Remove** act on the selected meter or custom item.

## Link meters

A link can be made on the diagram or in the detail pane. Both make the same link.

- To put one meter under another on the diagram: move the pointer over the upper meter; a dot appears on its bottom edge. Drag from that dot to the meter that goes under it.
- To say what a meter measures on the diagram: drag from the meter's dot to a round box. A round box is there only once something measures it, so make the first link in the detail pane.
- In the detail pane: **Put under a meter…** and **Add a submeter…** choose the other meter.
- To remove a link: click the line, then **Remove link** at the top right or the Delete key. Or click the × beside it in the detail pane.

A meter can be under one meter only. A meter can measure several things, and a building can have several meters.

## Which meter a building's total is read from

A building's total for a utility is what gets used in every calculation: its consumption, its cost, its energy use per square foot. Plenum works it out from what you build here, and shows it under **Building totals** on the right.

- A meter with a Building type (Building Electrical Meter, Building Water Meter, and so on) that measures the building is the meter the total is read from. Choosing that type is how you say "use this one".
- If no meter on the building has a Building type, the total is every meter that measures the building. Two of them are added together.
- A meter under another meter is never added to it: the upper meter's reading already holds it.
- A virtual meter gives way to the meters under it. A virtual meter is a sum of the meters under it, so where one of those measures the building, that one is read and the virtual total is left out. A site total over a meter for one building and a meter two other buildings share is not what any of the three is read from.

Two cases look alike on the diagram and are not:

- *Two services.* Two meters each carry part of the building. Both measure the building, side by side. They are added, which is right.
- *Two meters on the same line.* The utility company's meter and your own meter read the same power, one after the other. Draw them as they are wired, the utility's meter above yours, and give the one you want used a Building type. The other is kept, is not added, and is published as measuring the same thing, so the two readings can be compared.

When a total adds several meters, **Building totals** says so in color. Check it is two services and not the same thing read twice. Publish says it again, for that building, in the box you confirm before its Utilities go out.

## What a meter measures

Under **Measures** in the detail pane, choose one of four kinds of thing. Each is picked from a list; nothing is typed by name or code.

- **Equipment**: something built in Mechanical. Choose the building, then click the equipment. Type in **Find** to narrow a long list.
- **Space**: choose the building, then a floor if the meter measures one floor, then a room if it measures one room. Click **Add space**.
- **Loop or system**: a loop or system built in Mechanical. A makeup water meter measures the loop it fills.
- **Custom**: something a meter measures that is not mechanical equipment — an MRI, a transformer, a breaker panel. Click one in the list, or click **New custom item…**, give it a name, a type and a building, and click **Add and measure**. If the type is not in the list (MRI, for example), click **New type…**, name it, and click **Add type**.

A custom item shows here and not in Mechanical. Click its box on the diagram to see it on the right: it takes a **Historian ID** like a meter, and it can be renamed, retyped and removed.

## Take something off the diagram

Click a round box, then press Delete or click **Remove from diagram**. Every link from a meter to it is removed and the box leaves the picture. The thing itself stays in the model: a building is still a building, an equipment is still in Mechanical. If several meters measure it, Plenum names them and asks once more before removing the links.

A custom item taken off the diagram is kept. It is listed under **Custom items not measured**, on the right, until a meter measures it again or you remove it.

## What you write on a meter

- **Meter ID**: your own number for the meter. Click **Save**.
- **Utility account**: the utility's account number for it. One account can be on several meters; a meter that shares its account lists the others under the box.

- **Historian ID**: the meter's record ID in the system that holds its history today. It is what lets a published model be matched to the data you already have. Leave it empty if there is none.

A Meter ID and a Historian ID can each be on one meter only: Plenum refuses a number that another meter already has and tells you which meter. Empty a box and save to take a number off.

- **Alias**: another name the meter goes by, such as its tag on the drawings. Click **Add**, type the name, and click **Add**; click the × on one to take it off. The meter is found by an alias wherever a meter is given by name, and its aliases are published with it. A custom item takes aliases the same way. Publish the building's utilities area again after you add or remove one.

- **Virtual meter**: tick it for a meter that is calculated from other meters and not read from a device.

- **Generation**: tick it for a meter that measures what the site produces, such as solar electricity or solar hot water. Leave it unticked for a meter that measures what the site uses. The tick changes no total. How production counts toward a building's use is decided by the building's meter: for example a virtual meter that adds what is bought and what is produced. Publish the building's utilities area again after you change it.

## Arrange the diagram

To move several boxes together, hold Shift and drag a rectangle round them, or hold Ctrl (⌘ on a Mac) and click each one. Then drag any one of them.

**Undo** (top of the diagram, or Ctrl+Z) takes back the last thing done on the diagram: a move, a link made, a link removed. It goes back one step each time, for as long as you stay on this picture. Adding and removing a meter are not undone this way.

Drag a box and it stays where you put it. From then on nothing else moves when you add or link meters; a new meter is placed in the middle of what you are looking at. **Reset layout** (top right, once you have moved something) lets Plenum lay it out again. Each view keeps its own arrangement: all utilities, each utility, each building.

## What this does not do yet

The diagram says how meters are wired. It does not calculate anything.

- A virtual meter is only marked as one. Plenum does not add or subtract meters to produce its value. A building's total names the meters to read; adding their readings is done by whoever reads the published tables.
- A meter that feeds three buildings is drawn as measuring three buildings. Plenum does not divide its reading among them.
- Points on a meter, unit conversion and scaling are not here yet.

## In Mechanical

Meters are not listed in Mechanical. An equipment a meter measures is still built there.
