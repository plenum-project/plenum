# Mechanical

Build the mechanical side of a building: its equipment, what feeds what, and what each piece is fed with. This is separate from Spatial. Spatial says where things are; Mechanical says how they connect.

Every change is saved as you make it. There is no commit step.

## The screen

- **Building**, beside the screen's name: which building's equipment is shown. Everything on the screen is that building's. *All buildings* shows everything.
- **Tree** and **Diagram** (top right): the same equipment as lists, or one loop drawn as a line diagram.
- **Left panel**, three tabs:
  - **Systems and loops**: the chilled water, hot water and air circuits the equipment is on.
  - **Equipment**: the equipment, listed one of two ways. **By what feeds it** is top-down: a plant, what it feeds, down to the rooms. **By zone** is floor, then HVAC zone, then the zone's supply box, exhaust box and rooms. **By type** lists every equipment once: each type with its count (Variable Air Volume Box, 228), and under it that type's equipment in name order; the find box matches an equipment's name or a type's.
  - **Spaces**: the building's floors and rooms.
  - On both, an equipment or a space that has points opens to list them.
- **Middle**: the action bar, and the details of whatever is selected.
- **Right panel**: **Spaces**, the building's floors and rooms, for tying equipment to the spaces it serves.

## Build order

Work from the top down.

1. Add the systems and loops the building has.
2. Add the plant.
3. Add the plant's parts.
4. Add what the plant feeds, and what those feed.
5. Tie the terminal units to their spaces.
6. Add the exhaust side.
7. Make the HVAC zones: each supply box with its exhaust partner.

You can do these in any order and come back to any of them. This order just means each thing you need is already there when you get to it.

Build one building at a time. When you work with an agent (the agent panel, or Claude over MCP), give it the building you are on: it looks up what is already there — the loops and systems, equipment by name or class, one equipment in full — rather than reading the whole model, which for a built-out building is more than it can read.

## Equipment

### Add equipment

- **A plant, or anything nothing else feeds:** on the Equipment tab with nothing selected, click **Add equipment**.
- **A part of the selected equipment:** click **Add part**. A plant's chillers, pumps and towers are its parts. An air handler's fans and coils are its parts.
- **Something the selected equipment feeds:** click **Add equipment it feeds**. A plant feeds air handlers. An air handler feeds VAV boxes.

In the form:

1. Type a few letters of the type and choose it from the list (for example "chill pl" for Chiller Plant, "vav" for Variable Air Volume Box). The type always comes from Brick's list; it cannot be typed in freely. When Brick has no type by the words you typed, the list says so and offers the nearest types instead: close names, or the more general type the words name ("glycol chiller" offers Chiller).
2. Give it a name.
3. Choose its building. It starts as the building being shown, or the building of the equipment you are adding under.

### Buildings and names

Every equipment, loop and system belongs to a building, chosen when it is added. Names can repeat across buildings: each building can have its own VAV-101.

- With one building showing, you see and pick from that building's equipment, plus anything in another building that is linked to it.
- Where a list mixes buildings, each name has its building in front: the building's code when it has one, else its name ("B12 CH-1"). That is the case with *All buildings* showing, on a campus loop's list of equipment and its diagram, and for equipment of another building at the edge of one building's view. Inside one building's view names are shown bare. The stored name does not change; hover over a name to see its building.
- A plant that serves several buildings belongs where it physically is: one building, or the site for a campus plant. It feeds equipment in the other buildings and shows in each of their trees.
- With one building showing, equipment in another building that this building's links reach is listed greyed, with its building in front of its name: "Plant 2 CH-1". It shows where the building's water or air comes from; what is beyond it is not shown. Choose that building to work on it. A campus loop is described under "Campus loops" below.
- The building's code is what its space inventory calls it (Data integration, Identifiers). The assistant's and the command line's lists do the same: a list across buildings gives each equipment a `display_name` with the building in front, and keeps `name` as stored.

When asking the agent about equipment whose name is used in more than one building, give the building too, as "Building/Name" (for example "Annex/VAV-101").

If the equipment above is on any loops, the form shows them as tick boxes. Tick the loops the new equipment is connected to.

### Inlets and outlets

When a 223 model was read into the building (Model check, Read in a 223 file), a selected equipment shows **Inlets and outlets**: each opening the model gave it, what flows through it, the duct, pipe or wire it is on, and what is at the other end. Click an equipment at the other end to go to it. They come from the project's file and are not edited here. An equipment no file described has none.

### Part or feeds?

- **Part** means "is made of". A chiller is a part of the plant. A part belongs to one equipment only.
- **Feeds** means "is upstream of". Something flows from one to the other.

### What flows along a link

Each link under **Feeds** and **Fed by** has a small list beside it that starts as **medium not recorded**. Pick what flows along that link: air, chilled water, hot water, steam, natural gas and so on. The common ones are first; the rest of the list is every medium of ASHRAE Standard 223.

Pick one only where you know it. Plenum never guesses a medium, and a link with none is simply not recorded. An air handler fed by a plant and feeding boxes has chilled water on the first link and air on the second.

A 223 model read into the building (Model check, Read in a 223 file) fills the medium of the links it describes where nobody had picked one.

The medium goes to the published tables: each feeds link carries it, and a chain from one thing to another carries it when every link of the chain has the same one. To take a medium away, pick **medium not recorded**.

### Equipment with more than one source

An air handler fed by a chiller plant and a boiler plant is one air handler with two sources.

1. Select the air handler.
2. Click **Add a source…** and choose the second plant.

The air handler then shows under both plants in the tree. It is the same air handler in both places; a change made in one place shows in the other.

To make existing equipment feed other existing equipment, select the upstream one and click **Feed existing equipment…**.

### Rename, change type, remove

Select the equipment and use **Rename**, **Change type** or **Remove** in the bar.

Removing an equipment removes its links and its points. Its parts and whatever it fed are not removed; they stay, without it.

### Out of service: decommissioned or shut down

An equipment that is decommissioned, or shut down for works, stays in the model: its links, facts and history are kept, and it can come back. Select it and, under **Service**, click **Take out of service…**. Give the day it went out (today when left empty) and, if you like, why. **with its parts** (on unless you clear it) takes its parts along: an air handler's fans, a plant's chillers. Click **Check what changes** to see every equipment that would change and how many points each has, then **Take out of service**.

What changes from that day:

- Its points are no longer read from their devices. The device is not switched off: a controller that also serves other equipment is read for them.
- A source that sends data on its own (a sync source, an MQTT broker) keeps sending; what arrives is kept in Plenum but not sent to the data foundation.
- Data quality stops looking at its points, and what it found before no longer waits for you. Home and the device list no longer count its points, so a device whose only points are these is not shown as gone quiet.
- Mechanical hides it. Tick **Show out of service** to see it, greyed, with the day it went out.
- The published model says it, on the equipment and on each of its points, with the day, so analytics can leave it out from then.

Trends still shows the history it had. To put it back, select it and click **Back in service…**, then **Put back in service**: its points are read again from the day you give. Every change is in Activity, with who made it and why.

Out of service is about whether the equipment runs. Whether its model was checked in the field is a different question, and this is not where it is recorded.

### Located in

**Located in** is where the equipment physically is. It is not what the equipment serves. A VAV box may hang above a corridor and serve two offices.

- A new equipment is located in the building chosen when it was added.
- To say where in the building: click **Set…**, then click the floor or room in the Spaces pane. It is still in that building.
- **Clear** removes the location, and with it the building.

## Many at once: a table

Adding one equipment at a time suits a plant. For a floor of terminal units, give the agent a table: drop a CSV or spreadsheet into the agent panel, or paste the rows into the chat. It reads every row, shows what it would build counted against the whole table, and builds it all when you say go. Nothing is built while any row has a problem.

One row is one equipment. The columns, in any order:

- name and type are needed. The type can be your own word for it ("VAV", "FCU"): the agent asks what each word means once, not once per row, and remembers the answer.
- historian_id: its record id in the system that holds its history today.
- located_in: its building. If every row is in one building, say so once and leave the column out.
- part_of, fed_by, on (the loops it is on), feeds (the rooms it feeds). Where a cell names several, separate them with a semicolon: `AHU-1A;AHU-1B`.
- exhaust_name, exhaust_type, exhaust_feeds: for a supply box that has an exhaust box. The row makes both. The rooms the supply box feeds feed the exhaust box, and the exhaust box feeds what exhaust_feeds names (the exhaust fan). If the exhaust boxes are named from the supply boxes (VAV-201 and EAV-201), tell the agent the rule and leave the column out.

- Facts: any other column headed with a fact's name is recorded on the row's equipment: Manufacturer, Model, Serial number, Asset tag, Installed, Commissioned, Control. If your header reads differently ("Model #"), tell the agent which column it is. Tell the agent where the table came from (your maintenance system, a balancing report) and the facts are recorded as that source's. An exhaust box with its own asset tag or model gets a row of its own.
- Design facts (Design airflow, Design cooling capacity, Motor power, and any your site added) are columns too: a design schedule is one table, one row per equipment, with the schedule as its source. A column is in the fact's own unit unless its header ends with another in brackets: `Design airflow (L/s)`.

Ask the agent for the template to get an empty table with these columns.

Names are looked up in the row's own building first, so `201` is that building's Room 201 and `AHU-1A` is that building's.

The table is read once. What the agent shows you is kept for a day as a plan, and your go builds that plan: the same rows, read the same way, even if the file changes in between. A plan is built once.

Running the same table again makes nothing twice. A row whose equipment is already there has its missing links and its missing Historian ID added. A row that disagrees with what is there (another type, another Historian ID) is reported and nothing is changed. A fact is the exception: load the table again with a corrected model or asset tag and the fact is changed to what the table now says.

## Spaces: what equipment serves

Select an equipment, then tick spaces in the Spaces pane.

The dropdown at the top of the pane sets what a tick means:

- **tick what X feeds:** the equipment supplies that space. A supply VAV feeds its rooms.
- **tick what feeds X:** the space supplies the equipment. A room feeds its exhaust or return box.

Any combination works:

- One VAV feeding one room.
- One VAV feeding several rooms: tick each room.
- One room with several VAVs: tick the room on each VAV.

In the pane, a green dot and name after a space shows what feeds it. An arrow and name shows what the space feeds.

### The exhaust side

Supply air goes equipment to space. Exhaust and return air go space to equipment.

1. On the Equipment tab with nothing selected, add the exhaust box (nothing mechanical feeds it).
2. Select it, set the Spaces dropdown to **tick what feeds X**, and tick its room.
3. With the box selected, click **Add equipment it feeds** and add the exhaust fan.

The tree shows the exhaust side from the fan down: the exhaust fan is at the top (or under its AHU, when it is the AHU's part) and each exhaust box it feeds is listed under it. An exhaust box that feeds nothing yet stays at the top until it is linked.

Brick has no separate type for an exhaust VAV. Use Variable Air Volume Box; its links show which side it is on.

## HVAC zones: a supply box, its exhaust partner, their rooms

A supply box and the exhaust box that takes the air back serve the same rooms. An HVAC zone says that once. This is how Brick models it:

- the supply box feeds the zone,
- the zone feeds the exhaust box,
- the zone holds the rooms.

The rooms are listed in one place, on the zone, so the supply side and the exhaust side cannot disagree.

### Make a zone

1. Tie the supply box and the exhaust box to their rooms first (the section above).
2. Select either box and click **Make zone**.
3. The name starts as the box's number: VAV-421 gives Zone 421. Change it if you like.
4. Choose the box on the other side. When a box with the same rooms exists, it is chosen for you; check it.
5. Click **Make zone**.

The zone takes the rooms the two boxes were tied to. The boxes' own room links are removed, because the zone now holds them. If the two boxes had different rooms, the zone gets all of them.

What flowed along the box's room links (air, as a rule) moves to its link with the zone. If a box's room links had different mediums, its zone link gets none and the result names the box: pick the medium on that link. Removing a zone gives the rooms their links back with the medium on them.

A zone is placed on the floor its rooms are on. If its rooms are on more than one floor, it is placed on the building.

For a whole building, give the agent the pairs (or the rule that pairs them, such as VAV-421 with EAV-421). It shows how many zones it would make and how many room links they replace, and makes them all when you say go.

### Work with a zone

On the **Equipment** tab choose **By zone**. Each floor lists its zones; a zone opens to show its supply box, exhaust box and rooms. The search box finds a zone by its own name, a box's name or a room's name. Boxes that are tied to rooms but have no zone yet are listed at the bottom under *Not on a zone*.

Select a zone to change it:

- **Rooms:** tick or untick rooms in the Spaces pane. Selecting a box that is on a zone does the same: its ticks are the zone's rooms.
- **Add a supply box…** and **Add an exhaust box…** put another box on the zone. A large open area can have two supply boxes on one zone.
- **Rename** changes the zone's name.
- **Remove zone** takes the zone away. Nothing is lost: its boxes are tied to its rooms directly again.

Rules:

- A box is on one zone.
- A room can be in two zones (an open area that two box pairs share).
- A box on a zone has no rooms of its own. To add a room, add it to the zone.

Zones are not listed in Spatial. A room there shows what feeds it through its zone, for example Zone 421 ← VAV-421 ← AHU-1.

## Systems and loops: what equipment is fed with

A plant may supply chilled water to some equipment and hot water to other equipment. That is recorded with loops, not on the feeds link.

- **A loop** is the set of equipment connected to one circuit: a chilled water loop, a hot water loop, a condenser water loop, an air loop.
- **A system** is what loops belong to. The system's type says what kind it is, for example Heat Recovery Hot Water System.

### Add systems and loops

1. Open the **Systems and loops** tab.
2. With nothing selected, click **Add system** or **Add loop**.
3. To add a loop under a system, select the system and click **Add loop**.

A system opens to show its loops. Click the arrow beside it to fold it.

A loop does not have to be under a system. To put an existing loop under one, select the loop and click **Put under a system…**.

### Put equipment on a loop

Put every equipment connected to a loop on it: what produces the water or air, what moves it, and what uses it. An equipment can be on several loops.

- From the equipment: select it and click **Put on a loop…**.
- From the loop: select it and click **Put equipment on this loop…**.
- While adding equipment: tick the loops in the add form.

Put equipment on a loop, not on its system: the diagram draws loops. An equipment import whose `on` column names a system says so in its result.

Meters are not linked here. A meter (a BTU meter on a loop, say) is linked on **Utilities**, to what it measures; Mechanical refuses a link to a meter, because it does not show meters.

### Not on any loop

At the bottom of the **Systems and loops** tab, *Not on any loop* lists the equipment that is on no loop. The diagram draws one loop at a time, so this equipment is on no diagram until it is put on a loop. A part of something that is on a loop is not listed.

### Example: a heat recovery plant

The plant makes chilled water and hot water. It feeds air handlers both, reheat VAV boxes hot water only, and fan coil units chilled water only.

| Equipment | Chilled water loop | Hot water loop |
|---|---|---|
| Plant | yes | yes |
| Air handlers | yes | yes |
| VAV boxes (reheat) | no | yes |
| Fan coil units | yes | no |

Make the hot water system a Heat Recovery Hot Water System. That is where Brick records that the heat is recovered. The plant itself is a Chiller Plant.

### Air loops

An air loop is one path of air. Two air handlers that discharge into a common plenum are on the same air loop, together with the boxes downstream of it.

### Campus loops: plants that serve several buildings

A campus (district) chilled water loop runs from central plants to many buildings. Model it as Brick does, with no made-up "connection" or "piping" equipment:

1. Add the campus loop on the site: Add a loop (Chilled Water Loop) and choose the site, not a building, as where it is. It belongs to no one building.
2. Put each plant on it: Each chiller plant, in the building it is really in, goes on the campus loop.
3. Join each building's own loop to it: Select the building's chilled water loop and click **Connect to a supplying loop…**. Choose the campus loop and the equipment the two loops share: the building's heat exchanger, or, where the campus water runs straight through the building, its entry pumps or valve. That equipment is put on both loops. That is the whole join.

Plenum works out which loop supplies which: the side with the chillers or the plant on it supplies the other. When neither has one, the loop reaching more buildings supplies. The loop's details show **Supplied from** Campus CHW **across** HX-1, and the campus loop lists the loops it **Supplies**. Each line says whether it was *worked out* or *stated*.

When Plenum reads it wrong, or the water goes both ways, say which way:

- When you connect: the connect form has **which way**: worked out by Plenum (the default), the other loop supplies this one, this loop supplies the other, or both ways.
- On a loop already joined: under **Campus water**, choose from the list beside the join.
- **Both ways** is for a building with its own plant that feeds the campus loop and also takes from it. Each loop then lists the other as **Both ways with**, and on the diagram the equipment they are joined across is on the source side of both loops, marked "⇄".
- What you state wins over what Plenum works out, everywhere: the details, the diagram, the building's edge and what is published. Choose *worked out* to take your statement away.

With one building showing:

- The building's loops and equipment are shown as usual, with the heat exchanger or pumps where the campus water comes in.
- The plants on the campus loop are listed greyed, with their building in front ("Plant 2 CH-1"), so you can see where the water comes from. Nothing beyond them is shown: the rest of the campus is not pulled into this building.
- The campus loop shows too, because this building's equipment is on it.

When published, the campus loop is one row with no building, whichever buildings are published; each building's loop row names the loop that supplies it and the equipment it is joined across, and says whether that was stated. When the water goes both ways, each loop's row names the other.

This works the same for a campus hot water or condenser water loop. Air loops are not joined this way.

### What loops do not show

Plenum shows the loops each equipment is on, and the equipment on each loop. It does not label an individual feeds link with a loop. An air handler and its reheat boxes are both on the hot water loop, but the air handler feeds them air.

## Points

Points are bound, named and changed on **Data integration**, not here. This screen shows them, to read:

- An equipment or a space that has points opens in the tree to list them, in every list: **By what feeds it**, **By zone**, **By type**, and the equipment listed as on no loop. A loop or a system opens to the points that are its own.
- The selected equipment's **Points** list shows each point with the device it is read from, its name there and its unit, and the room its sensor is in when that was said.
- Click a point to see what it has. **Change it on Data integration** opens the same point there, where its name, unit and value can be changed. Click the owner's name under the title to go back.
- **Bind or change points on Data integration**, under the list, goes to that page.

## More about an equipment

### Historian ID

Select an equipment and fill in **Historian ID**, then click **Save**. This is the equipment's record ID in the system that holds its history today. Plenum's own ID stays the equipment's identity; the Historian ID is what lets a published model be matched to the data you already have.

- One ID can be on one equipment only. Plenum refuses an ID another equipment has, and names that equipment.
- Empty the box and save to take it off.
- It is optional. Equipment with no record elsewhere leaves it empty.

### Facts: maker, model, asset tag, control

Select an equipment. Under **Facts** are the things worth knowing about it that are not links: Manufacturer, Model, Serial number, Asset tag (its number in your maintenance system), Installed, Commissioned and Control. Fill one in and click **Save**. A meter takes the same facts; ask the agent to set them on a meter.

- Control says how the equipment is controlled: BAS, or None (mechanical) for a device with no controller, such as a venturi valve set by a screw. Set it on equipment that will never have points, so it is not counted as equipment whose points are still to be connected.
- A fact that came in with a table shows where it came from (*from cmms*). Type over it to record your own value; yours is the one in force, and the table's stays on record.
- Empty a fact you typed and save to take it off. A value that came from a table is not cleared here: correct the table and load it again.
- The facts are published with the equipment.
- Most of these are the standard's own (REC, which Brick uses for an asset). Control is Plenum's. For a fact that is not in the list, add your own (below).
- A value that is a web address (starting `https://` or `http://`) shows as a link that opens in a new tab: a submittal, a drawing, a page in your maintenance system. Nothing else becomes a link.

For many equipment at once, put the facts in the equipment table as columns (see "Many at once: a table").

### Design facts

A design fact is how the equipment was meant to run: its design airflow, cooling capacity, motor power, design flow. With it, how the equipment runs can be compared with how it was designed, and a design or simulation tool can be given what it needs.

Each type of equipment comes with its own design facts, under **Design** in its Facts, named the same at every site:

- A chiller: Design cooling capacity, Design COP, Design kW per ton, the design chilled water and condenser water flows and temperatures, Rated power input.
- A boiler: Design heating capacity, Design efficiency, Design water flow, the design hot water temperatures.
- A cooling tower: Design heat rejection capacity, Design condenser water flow and temperatures, Design wet bulb temperature.
- A pump: Design flow, Design head, Motor power, Design efficiency, Design speed.
- A fan: Design airflow, Design static pressure, Motor power, Design efficiency, Design speed.
- An air handler: Design airflow, Design minimum outside airflow, Design cooling and heating capacity, Design static pressure, Design supply air temperature.
- A terminal unit (a VAV box): Design cooling maximum airflow, Design minimum airflow, Design heating maximum airflow, Design heating capacity.
- A coil: its design capacity, airflow, water flow, entering and leaving air and water temperatures, and pressure drops.
- A heat exchanger, a heat pump, a motor, a drive, a tank, a humidifier and a transformer have theirs too.

Fill one in and click **Save**. A field left empty is fine: fill in what you know. Each has a unit, shown beside it (tons, cfm, gal/min, °F). To record a value in another unit of the same kind (kW instead of tons, L/s instead of cfm), ask the agent to set it with that unit, or say the unit in a table's header (below); the unit is kept with the value. A unit of another kind is refused.

To load a whole design schedule, put the design facts as columns of an equipment table, one row per equipment, headed with each fact's name, and give the table's source (the document it came from) when you load it: each value then shows where it came from. A header may end with its unit in brackets: `Design airflow (L/s)`. See "Many at once: a table".

The design facts are published with the equipment, each with its unit, and the ASHRAE 223 export writes each one as a property of the equipment.

### Add a fact of your own

When a fact you use is not on the list, add it:

1. Select an equipment of the type, for example a chiller.
2. Under **Facts**, click **Add a fact…**.
3. Give it a name (Design capacity), choose **number** (or whole number, text, yes or no), and give the unit (tons) if it is a number.
4. Choose what it applies to: every Chiller (the type of the equipment selected, and every type under it), or **every equipment**.
5. Click **Add**. The fact is now a field on every equipment of that type. Fill it in and click **Save**, as with any fact.

A fact of your own is a column of an equipment table too, once it is defined.

**Facts this site defined…**, under Facts, lists every fact your site added, by type, with its kind, unit and how many equipment have a value. **Remove…** takes away one that was a mistake: it stops being a field. The values already typed are kept and show with the other facts, so nothing is lost; clear them if they are wrong too. Plenum's own facts cannot be removed.

### The asset tag and your maintenance system

Plenum is not asset tracking software. The asset tag is made and kept by your maintenance or asset system. Record it in Plenum as the Asset tag fact, as an alias, or both, so the two systems' records join on it. Plenum does not make up asset tags.

### Alias: an equipment's other names

Large equipment often goes by more than one name: the name on the drawings, the name on the BMS, what the operators call it.

- Select an equipment. Under **Alias**, click **Add**, type the name, and click **Add**. Add as many as it has.
- Click the × on an alias to take it off.
- An alias finds the equipment wherever you give an equipment by name, in any mix of capitals. The assistant finds it by an alias too.
- The equipment still shows under its one name. To change that name, use **Rename**.
- Aliases are published with the equipment, so whatever reads the published model can find it by any of its names. Publish the building's mechanical area again after you add or remove one.
- Two equipment in one building can have the same alias. Plenum says so when you add the second, and then asks which one you mean when you use it. The same alias in two buildings is ordinary and is not mentioned.
- You do not need one for every box. An alias is worth adding where people really use a second name.

## The diagram

Click **Diagram** (top right) to see one loop drawn from the model. Click **Tree** to go back to the lists. Both show the same model; nothing is drawn by hand.

The list at the top left chooses the loop. The diagram draws the equipment on that loop, in the loop's color: blue chilled water, red hot water, teal condenser water, green air. Equipment appears once it is put on the loop (**Put on a loop…** in the middle pane). The whole building is not drawn at once; what is on no loop is listed under **Systems and loops**.

A water loop is drawn as a ring:

- The source side is on the left: what makes the loop's water (a chiller, a boiler, a heat pump, a plant), the equipment the loop takes water across from a loop that supplies it (a heat exchanger, entry pumps, labelled "from Campus CHW", or "⇄ Campus CHW" when the water goes both ways), and anything else on the loop that nothing else on the loop feeds. A plant is on the source side whether or not it has a *feeds* link: on a campus loop, every plant is drawn there, not beside the loads.
- A supply line runs along the top. Every other equipment on the loop hangs from it.
- A return line runs along the bottom, back into the sources.
- The lines are the loop itself. They are not single *feeds* links, so links are not drawn or removed on a water loop's picture; do that in the middle pane.

An air loop is drawn as a path, left to right: the air handler, the boxes it feeds, the zones, the exhaust boxes the zones feed, the exhaust fan. Each arrow means *feeds*. The zones are one box that says how many zones and rooms the air goes through; they are listed under **Equipment**, **By zone**.

On both:

- A box is an equipment. Its parts that are on the loop are drawn inside it.
- A box shows its zone, for example "→ Zone 421", or how many rooms it feeds when it has no zone; hover to see their names. "←" means the space feeds the box (the exhaust side).
- Four or more alike are drawn together in rows inside a dashed frame: the boxes of one air handler, the exhaust boxes of one fan, the reheat boxes on a hot water loop.
- Click a box to select it. Click it again, or click the background, to clear the selection. The middle pane shows it and everything there works as it does from the tree. The diagram redraws after each change.
- A box is as wide as its text, so a long name is not cut off. Boxes in a dashed frame are all as wide as the widest one, so they stay in rows.
- Drag the background to move, scroll to zoom. The buttons at the bottom left zoom and fit the diagram to the panel.

### Build on the diagram

- To draw a link: move the pointer over a box; a dot appears on its edge. Drag from that dot to another box. The first box now feeds the second. This is the same link the middle pane makes.
- To remove a link on an air loop: click the line, then **Remove link** at the top right or the Delete key. Both equipment stay. A line to or from a dashed frame stands for many links, so it is not removed here; remove those in the middle pane.
- To move a box: drag it. It stays where you put it, and from then on nothing else moves when the model changes. New equipment is placed by Plenum until you move it. Parts stay arranged inside their plant, and boxes inside a dashed frame stay in their rows; drag the plant or the frame to move them together.
- To move several boxes together: hold Shift and drag a rectangle round them, or hold Ctrl (⌘ on a Mac) and click each one. Then drag any one of them.
- **Undo** (top of the diagram, or Ctrl+Z) takes back the last thing done on the diagram: a move, a link drawn, a link removed. It goes back one step each time, for as long as you stay on this picture. What is done in the middle pane is not undone this way.
- **Reset layout** (top right, once you have moved something) forgets where you put the boxes and lets Plenum lay the diagram out again.

Where you put the boxes is only the drawing. It changes nothing about the model, and each loop keeps its own arrangement.

## What feeds a room

Spatial shows spatial facts only. What serves a room is seen here, in Mechanical:

- In the **Spaces** pane, each room names the equipment that feeds it, after a dot (●).
- Ask the agent "what feeds room X". It follows each chain back to where it starts (for example VAV-201 ← AHU-1 ← Chiller Plant) and says what the room supplies (for example EAV-201 → EF-1).

Spatial does not list equipment in its tree. It shows spaces, the points on a space, and the equipment points that are located in it. Points are added and removed on Data integration.

## Refused actions

Plenum refuses a link that cannot be right and says why:

- An equipment cannot feed itself or be a part of itself.
- A part cannot belong to two equipment.
- A loop cannot be under two systems.
- A space cannot feed a space.
- A room cannot be tied to a box that is on a zone: add the room to the zone.
- A box cannot be on two zones.
- A box that is still tied to rooms cannot be put on an existing zone: remove those ties first, or make its own zone.
- A loop or system does not feed anything; equipment is put on it.
- A point without a name from the list, or two points with the same name on one equipment.
- A point that is already on an equipment, a space, a loop or a system: remove it there first.

## When Brick does not accept a link that is right

Plenum follows Brick, and the Model check (its own page, in the list on the left) lists what Brick does not accept. Sometimes the model is right and Brick's rule is too narrow. Brick lets HVAC equipment feed only HVAC equipment, a valve or a space, so a heat exchanger that feeds a domestic hot water tank or a solar thermal collector is listed, although that is how the water flows.

Leave the link as built and approve the finding as a deviation:

1. Run the Model check.
2. On the finding, choose Approve deviation and type why the model is right as built.
3. Choose Approve.

The finding moves to the approved deviations, with the reason, who approved it and the date, and it no longer fails the check. An admin or an operator approves; a viewer can read them.

- Each finding is approved on its own. There is no rule that approves a kind of link everywhere.
- Revoke withdraws an approval. The finding is a violation again; who revoked it is kept.
- Removing the link, or either equipment, removes its deviation.
- An approval the check no longer reports is listed separately. Revoke it: there is nothing left for it to cover.

Do not approve a finding to make the check pass. If the link is wrong, fix the link.

## Not here yet

- Equipment templates.
