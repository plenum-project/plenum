# Publish

Publishing copies the model to the data foundation, where the people and the agents who ask questions read it. Nothing you build in Plenum reaches them until you publish it here.

## What is on the screen

- At the top, one line that says whether anything needs publishing, and how much: the areas, and the buildings they are in. Beside it, the store Plenum publishes to. An admin sets it in **Settings**, under **Data foundation**.
- A yellow note when equipment, zones, loops or meters are in no building. They are in no publish until each has a location where it was built (**Mechanical** or **Utilities**). A meter also counts as placed when it measures a building or anything in one.
- The buildings, grouped by site. A site that needs nothing is folded to one line that says how many of its buildings have each area published; click the line to open it. A site with something to publish is open.
- **Needs publishing** shows only the buildings with something to publish, and the page opens on it while there are any. **All buildings** shows every building.
- One row per building, with the state of its **Spatial** area (floors and rooms), its **Mechanical** area (equipment, HVAC zones, loops and systems), its **Utilities** area (meters, and equipment only a meter knows) and its **Wiki** page, how many of each Plenum holds now, and the day it was last published. Hold the pointer on the line under a state for the exact time.
- The last column, **Point data**, is different: it is a switch. It says whether the building's samples are being sent to the store. See Point data below.
- A dash where there is nothing to publish: nothing is built there, and nothing was published.
- **record only** under Spatial: the building has no floors or rooms loaded, and its own record is published.
- **All building records**: each building's own record (its name, code, address, gross area, year built and other names) and the sites above them. It says how many the store does not hold as they are now.
- **Recent publishes**: the last publish on its line; click it for who published what, and when.

## The states

- A dash: nothing of it is in the store, and there is nothing built to publish.
- **needs publishing** (yellow): it is built in Plenum and has never been published. Readers do not have it yet.
- **up to date**: the store holds exactly what is in Plenum.
- **changed since last publish**: something was added, removed, renamed or edited in Plenum after the last publish. Readers still see the earlier publish until you publish again.

## The order to publish in

1. Publish a building's **Spatial** area when its floors and rooms are right. The building's own record, and its site, go with it: there is nothing to publish before a building.
2. Publish its **Mechanical** area when its equipment, zones and loops are right. This also writes what serves what: every chain from a plant or an air handler down to the rooms, and from the rooms out through the exhaust.
3. Publish its **Utilities** area when its meters are right. This also writes how the building's total for each utility is formed: which meters to add up, with submeters left out so nothing is counted twice.

Each area is published on its own. Publishing Mechanical again does not touch Spatial. Mechanical and Utilities can be published in either order.

## The wiki page

A building's **Wiki** page (written on the **Wiki** screen) is published from its own column, whenever the page is right. It does not wait for Spatial; the building's own record goes with it, as it does with Spatial.

- A building with no page shows a dash: there is nothing to publish.
- After the page is edited, the column shows **changed since last publish**. Readers see the earlier text until you publish again.
- If the page was taken down after it was published, the column shows as changed too. Publishing then removes the page from the store.

A meter that measures two buildings is published with both. If you change it, both buildings show as changed.

## Point data

The four areas are the model: what you built. Point data is what the building's devices say, minute by minute. You do not publish it each time. You start it once, and it keeps flowing.

- **off**: the building's points are sampled and kept in Plenum. Nothing of them is in the store.
- **Start streaming…** publishes the building's points as they are now, and from then on sends their samples to the store every few minutes. The samples Plenum already holds are sent first; a building with weeks of them takes a while to catch up. Start it when the building's points are right. The areas its points are on must be published first: **Mechanical** for points on equipment, **Utilities** for points on meters. The row says which one it waits for.
- **streaming**: samples are being sent. The line under it says how many points are sending and the time of the newest sample in the store.
- **streaming · changed**: a point was bound, changed or removed after the last publish. What was published keeps streaming. The change waits for you: click **Publish…** in the column.
  - A point you bound since sends nothing until you publish. Then its samples are sent, the ones kept while it waited too.
  - A point whose unit, kind or binding you changed stops sending until you publish. After that it sends under the new setup. What was sent before stays as it was sent.
  - A point you renamed, moved to other equipment or gave another class keeps sending. Readers see the new name once you publish.
  - A point you unbound or removed keeps its row in the store, marked removed, and its samples stay.
- **not sending** (red): the last run could not reach the store. Nothing is lost. The samples wait in Plenum and go when the store answers.
- **Stop streaming…** stops the sending. What is in the store stays, and **Start streaming…** goes on from where it stopped.

A meter's points are the building's points: they start with this switch, not with Utilities.

### Devices

A building's devices are published with its points: each device Plenum reads, with its address, maker and model where known, and what it serves, down to the rooms. A reader can ask which devices are in a building, which serve a room or a floor, and what a device touches if it stops.

- There is nothing extra to press. Adding, renaming or removing a device, or changing its address, turns the column to **streaming · changed**; it is sent when you publish.
- A device belongs to the building its points are in. A device none of whose points are used yet goes with the devices filed under the same path, when those are all in one building. When nothing says which building a device is in, it is not published until one of its points is bound.
- Whether a device is online is not published. **Data sources** shows that.
- Points another system sends (a sync, Haystack or MQTT source) have no device here: Plenum does not know what they were read from.

Every sample is sent unless a sampling rule says to keep fewer for a group of points (**Settings**, **Sampling rules**). A rule set or changed turns the column to **streaming · changed** for the buildings it touches, and applies when you publish.

**Publish all** publishes a change to point data that is streaming, with everything else that changed. It never starts a building's point data.

**Start streaming all (n)…** starts every building whose point data is not streaming yet, in one step: each one's points are published and its samples start flowing, as **Start streaming…** does for one building. It lists the buildings first, with their point counts, and names the ones left out because an area their points are on is not published yet (run **Publish all** first, then this). Hidden buildings are left out; start one from its row. If one building fails, the others still start and the message names it. On the command line: `plenum publish start --all`.

Plenum keeps a sample for 90 days after it is in the store, then deletes its own copy. A sample that was not sent is never deleted by age. An admin changes the number of days in **Settings**, under **Data foundation**.

## Import history

A building that starts streaming has its samples from that day on. **Import history…**, in the Point data column of a building that has been started, brings in the years before, from the system that held them. It is done once per building.

The history does not go straight into point data. It waits first in a **landing table** in the data foundation, under the ids of the system it came from. You then copy it across, and Plenum puts each row under the point that carries that id as its **historian id**.

1. Check the first line: how many of the building's published points carry a historian id. A point with none takes no history. Give a point its id in the points table when you bind it, or ask the agent to set it, then publish the building's points again.
2. **Send a file…** sends a CSV to the landing table: one row a sample, with columns `source_id`, `ts`, `value` and, where a number is not in the point's unit, `unit`. A time with no offset is read as UTC. Nothing is in point data yet. A large site's history is sent to the landing table by other means; the months then appear here the same way.
3. The table lists each month that has rows, and whether it is **waiting**, **copied** or **failed**.
4. **Copy into point data** copies every waiting month, one after another. **Run again** on a failed month copies that month alone. Copying twice is safe: only what a point does not already have is added.
5. Read what was left out. A point whose history is in a unit that cannot be converted to the point's is not copied, and the box says why. Source ids that no published point claims are listed at the foot: an id there that should be a point's is a historian id that is missing, misspelled or not published.
6. Look at the building in **Trends**. When it is right, **Clear landing rows…** deletes the building's rows from the landing table, so the store does not hold the history twice. This cannot be undone.

Three rules decide what is copied:

- A point's history stops at its first sample from Plenum. The two never cover the same time.
- A number in another unit is converted. One that cannot be is left out.
- Imported samples are marked as imported (`source = historian`) and carry no alarm or fault flags.

If a point was given the wrong historian id, its history is another point's. Ask the agent to take the point's imported samples out (`remove_history`), put the id right, publish the points, and copy again. Where an id meant something else before a certain date, the agent can set the date that point's history starts from (`set_history_start`).

Data quality checks do not yet run over imported history.

## Many buildings at once

If you build one building at a time, you never need this part.

- **All building records**, **Publish all building records…** sends every building's own record in one step, the hidden ones too. Use it when you have loaded a whole portfolio, or changed a fact such as gross area on many buildings. A building that has no rooms yet is then known to readers as a building that exists and is not published.
- **Publish all (n)…** publishes everything that needs it in one step: every area that has changed since it was published, and every area that is built and has never been published, wiki pages included. It lists them first and marks the ones going out for the first time, so check those before you confirm. An area with nothing in it is never sent. This is the button for "publish what I just built". Publish all building records does not send rooms, equipment or meters.
- A line above the buildings names the ones that are built and have none of it published.

## Publish

1. Click **Publish…** on the row. An area that is up to date has **Publish again…**, which shows when the pointer is on the row. Plenum shows what would be written, and whether anything changed. When you publish a building's Utilities and one of its totals adds several meters together, the box names them: right for separate services, double if two of them measure the same thing. Change it in **Utilities**, where every such total is marked.
2. Click **Publish**, then **Yes, publish**. Readers see the new rows as soon as it finishes.

A publish replaces everything of that building and area. A room you removed in Plenum is gone from the store after the publish.

If the store cannot be reached, nothing is published and the state stays as it was. Publish again when it is back.

## What is not here yet

A meter's unit is not filled in yet. A sender that reads an existing historian's history in bulk, and points that only that historian holds, are not here yet.

The model is always published by a person: Plenum never publishes it on a schedule, and the agent cannot publish, or start or stop point data. Point data is started by a person and then sent on its own. The agent can tell you what is published, what has changed since, and whether a building's point data is streaming. It can run the steps of Import history when builds over MCP are allowed, and shows you what each would do first.
