# Home

Home is where every building stands, on one page. Plenum does two things: it builds the model, and it brings in point data. The page shows how far along each one is, building by building, and what of it is published.

## What is on the screen

- At the top, the owner and the totals: sites, buildings, floors and rooms, points, and devices. Buildings and floors and rooms count what the table shows.
- **Ask the agent** (operators and admins): type a question or what you want done and press Enter. It goes to the agent panel, which answers there.
- **Buildings**: one row per building, with its code ("code 1234": what the building's space inventory calls it, set under Identifiers in Spatial) and its site under the name. Hidden buildings are left out, as in Spatial; **Show hidden (n)** above the table brings them in, dimmed. It is the same switch as the one over Spatial's tree, so it is on or off in both.
  - Under **Model**: **Spatial** is its floors and rooms, **Mechanical** is its equipment, zones, loops and systems, **Utilities** is its meters and what they measure. A dash means nothing is built there yet. Click a number to go to that page.
  - Under **Point data**: **Points** is how many of the building's points are bound to a data source, out of how many the model holds. Points arrive in two ways, and Home shows them apart:
    - **Devices** is how many devices Plenum reads those points from itself (through a node, or an MQTT broker), and how many of them are failing. **Sampling** is when the newest sample arrived from those devices: *sampling* while they keep coming, *stopped* when they have not.
    - **Synced** is the points another system sends (a sync source or a Haystack source), with how many there are. Their samples carry that system's own times, which can run hours or days behind (utility interval data does), so they are not judged by their newest sample: *synced* means the source has been in touch lately, *out of touch* means it has not, and the time is when it last was. A sync source's sites are not counted as devices.
  - **Published**: *nothing to publish*, *needs publishing* (built, none of it published), *changes to publish*, or *up to date*, over the areas that hold anything. Click it to go to **Publish**.
- **Needs attention** (operators and admins): what wants a person, in two lists, **Model** and **Point data**. Each line says how many and where it is dealt with. A red count is blocking. A sync or Haystack source that is out of touch is a line of its own, counted in its bound points; it is not counted among the failing devices.
- At the bottom: each node and when it last sampled, whether the analytics store is set up, and the version.

## A new install

With no buildings yet, Home shows the steps to start instead: name the owner in **Settings**, add a site and a building in **Spatial** (or drop a file of buildings, floors or rooms into the agent), add devices in **Data sources**, then build the equipment and bind points in **Mechanical**.

## Simulated values

**Simulated values** at the top of every page means this Plenum holds the sample building and its point values are made up: `plenum demo values` wrote them from a small model of an air handler, and no device was read. A few faults are planted in them on purpose (missing data, a stuck value, a spike, a reading out of range, a device that stopped) so that **Data quality** has something to find and you have something to clean. The building's page in **Wiki** lists them. A Plenum with real buildings never shows this.

## Where the numbers come from

Nothing on Home is its own figure. The model counts and the published state are the ones on **Publish**. The device counts and failures are the ones on **Data sources**. The model lines under Needs attention are the completeness checks, each counted against the whole population: "28 of 40" means 28 of the 40 are missing it. The ASHRAE 170 space type is asked only of healthcare rooms: a healthcare room class, a building classed Hospital or whose primary function names health care, or a building where some room already has one. An academic or office building is not asked. The ontology check is not on Home because it is run on demand: it has its own page, **Ontology check**.

A building's devices are the ones its bound points are read from. A device with no bound points belongs to no building yet, so it is in the totals and in Needs attention, not in a building's row.

The points of equipment taken out of service are not read, so they are counted as the building's points and not as any device's: a device whose only points they are is not shown as gone quiet.
