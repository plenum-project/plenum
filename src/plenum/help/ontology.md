# Ontology check

The ontology check reads the whole model, spatial, mechanical and utilities, and lists what the ontology does not accept. The ontology Plenum follows is Brick; the box under **Brick** names the release it checks against.

The page has five sections, each with a heading, one line on what it checks, then its release box (Brick and ASHRAE 223 only), its button and its results:

- **Brick**: is every class one Brick has, and is every link one Brick allows?
- **Point class vs. name**: points whose class says less than their name does.
- **Setpoints and their sensors**: setpoints that could be for more than one sensor.
- **ASHRAE 223**: the same model, checked against Standard 223's rules, one building at a time.
- **Read in a 223 file**: bring in a building handed over as a 223 model.

## Run it

1. Choose **Ontology check** in the list of pages on the left.
2. Under **Brick**, click **Check**. On a large model it takes a while.
3. **conforms** means nothing was found. Otherwise each finding is a row: what is wrong, and on what.

The result is not kept. Run it again after you change the model.

## Fix a finding

Most findings mean the model is wrong: a class that does not fit, a link the ontology does not allow. Fix it where it was built (Spatial, Mechanical or Utilities) and run the check again.

## When the model is right and the rule is too narrow

Leave the model as built and approve the finding as a deviation:

1. On the finding, choose **Approve deviation** and type why the model is right as built.
2. Choose **Approve**.

An approved deviation no longer counts as a violation. It is listed under the findings with who approved it, when and why, and it goes into the Brick export so a reader can see it. **Revoke** takes the approval back. If the model changes so the deviation no longer applies, the page says so.

Only an operator or an admin runs the check and approves deviations.

## Point class vs. name

The check above asks whether each class is one Brick has and each link one Brick allows. It does not ask whether the class says as much as the point's own names do, and Brick never requires that. So a reheat valve's command bound to the VAV box as a plain **Valve Position Command** passes: valid, and silent about which valve it opens. A fault rule that must tell a heating valve from a cooling valve cannot use it.

**Point class vs. name**, below the Brick findings, looks for two things:

- **Valve on its equipment.** A valve point whose owner is the box or the air handler, not a valve. Brick says what a valve controls on the valve itself: a Reheat Valve, Chilled Water Valve or Hot Water Valve that is part of the equipment owns the command. When the point's names say which (hot water, reheat, chilled water, steam, heating, cooling), the fix is named.
- **Name and class disagree.** The device's name says one kind of quantity (flow, temperature, pressure, humidity, valve, damper, speed, power) and the class says another: an airflow command classed as a valve command.

Choose **Check**. To fix every valve the words name at once, choose **Give N points the valve the words name**: it shows how many valve parts it makes and how many points it moves, then **Commit**. Each point keeps its id, its binding and its history; only whose point it is changes. Publish the building afterwards. A finding with no fix named is a question for a person: set the class on the point, or move it with `move_points`.

## Setpoints and their sensors

A loop's pumps often hold a differential pressure at two or three remote sensors, each with its own setpoint, and all of them are points of the loop. Brick puts them there and stops: nothing says setpoint **1A** is the target for sensor **1A**. A fault rule that compares what is measured with what was asked for has to guess from the names.

ASHRAE 223 says it with **has setpoint**, and Plenum keeps the same link between two points: this sensor, held to that setpoint. A setpoint is for one sensor; a sensor can have several (a zone temperature has a heating and a cooling setpoint).

**Setpoints and their sensors** lists each setpoint with no link where more than one of its owner's sensors fits it equally well: the same quantity (pressure, temperature, flow, humidity) and as many words of its class in common. A box's Effective Cooling Zone Air Temperature Setpoint fits its Zone Air Temperature Sensor better than its Discharge Air Temperature Sensor, so it is not listed: that pair is clear. Two remote Chilled Water Differential Pressure Sensors fit their setpoints equally well, so those are.

- When the names pair a setpoint with one sensor (the same qualifier after the class: **1A** and **1A**), **Fix** names it, and **Link N setpoints the names pair** links them all: it shows what it would do, then **Commit**.
- Otherwise a person decides. Link one with the assistant (`link_setpoints`) or on the command line: `plenum setpoints link "<setpoint>" --sensor "<sensor>" --commit`. `plenum setpoints unlink "<setpoint>"` takes a link away.

The link reaches the analytics store at the building's next publish of point data: the setpoint's row in `point` carries `setpoint_for_id` and `setpoint_for_name`. The ASHRAE 223 export writes it as `s223:hasSetpoint`.

## The Brick in use, and a newer release

The box under the buttons names the Brick the model is checked against: its version, the release file it came from, who loaded it and when. If the model uses classes that this Brick deprecates, the box lists them with the class Brick names in their place.

Nothing tells Plenum that Brick has published a newer release; someone looks on Brick's releases page. To move to one:

1. Download `Brick.ttl` from Brick's releases page.
2. Click **Check a newer release** and choose the file. The model is checked twice, against the Brick in use and against the new release, so it takes about twice as long as the check. Nothing is loaded.
3. Read what the release changes for the model:
   - **violations**, **warnings** and **approved deviations that still apply**, before and after.
   - **Approved deviations whose rule Brick reworded.** The approval still applies, but its reason was written for Brick's old words. Both are shown; read them again.
   - **Approved deviations this release no longer reports.** Brick now accepts what was approved, so there is nothing left to deviate from. After loading, revoke them.
   - **New findings**, and **findings this release no longer reports**.
   - **Classes the model uses that this release changes**: deprecated, with the class to use, or no longer in the release.
4. Click **Load Brick …** to make it the Brick in use, or **Discard**. Loading runs the check again, against the new release.

An upgrade never approves, drops or carries a deviation. Every run of the check matches the approvals to its findings again, so after a load they are whatever the new release makes them. The summary is kept with the release: **What this release changed when it was loaded**.

Only an admin checks, loads or discards a release. Everyone can read the box.

## ASHRAE 223

Under the Brick sections, the page has a second standard: ASHRAE Standard 223. Brick stays the ontology the model is built in. 223 is the same model said a second way, and checked against that standard's own rules. 223 also describes each equipment's inlets and outlets and the ducts and pipes between them. Plenum holds those where a 223 file read in gave them; where nobody recorded them, the check lists them as missing info, not as faults.

The box names the 223 release in use. A copy ships with Plenum, so there is nothing to download or load.

### Check a building

1. In the table, find the building and click **Check**. It takes a few seconds; a very large building takes longer.
2. Read the three numbers:
   - **Fails the standard**: what the model says that 223 does not accept. These are worth fixing, where the model was built. A finding that says "It" means each thing listed under it; where a rule names more than one thing, Y and Z are the others.
   - **Missing info**: what 223 asks for that is not in the model. 223 describes each equipment's inlets and outlets and the ducts and pipes between them. Plenum holds those where a 223 file read in gave them (below) and does not make them up, so in a building with no such file every air handler, box and chiller is listed here. This is expected and is not a fault of your model.
   - **No 223 class**: things whose Brick class has no 223 class.
3. Click **Show** for each kind of finding, with a count and a few of the things it is about.

The last check of each building is kept and shown until the next one. If the 223 release has changed since, the row says so.

If the page says the check cannot run on this host, the validator is not installed. It is an optional part of Plenum: an admin installs the wheel with the `s223` extra (runbook, section 2). Everything else on this page works without it.

### Reading a project's 223 file in

When a project hands over its building as a 223 model, read it into the building under **Read in a 223 file**. Plenum reads the file first and says what it would make and what it matches to things already in the building. Nothing is kept until you say so, and an import can be taken out again.

1. Choose the building next to **Into**.
2. Click **Read a 223 file in** and pick the file (Turtle, `.ttl`). It is read and nothing is kept yet.
3. Read what it would do:
   - **New** and **Matched**: equipment and spaces are matched to what the building has by name, and points by their BACnet device and object. A point that matches keeps its binding and its history. The rest is made new.
   - **Connection points, connections, junctions, domain spaces**: each equipment's inlets and outlets, the ducts, pipes and wires between them, where they branch, and the part of a room a system serves.
   - **Feeds links that follow**: an outlet joined to an inlet is a feeds link, with what flows along it. **Ways back** are the return ducts and pipes: they are kept as connections and make no feeds link, because feeds runs one way, from the plant to the rooms.
   - **Kept as said**: what the file says that Plenum has no place for. It is kept with the import and written back by the 223 export.
   - Whether **the file itself** passes 223's rules.
4. Click **Read it in**, or **Cancel**.
5. Click **Check again** on the building's row above, and publish the building again on Publish.

**Try the sample file** reads the 223 model that comes with Plenum: the air system of the sample building (`plenum demo`). Read it into that building to see what a handover looks like.

Each file read in is listed with who read it in and when. **Take out** says what removing it would take away, then removes it: everything that import made. What it only matched stays as it was.

What a file gave shows on Mechanical: select an equipment and see **Inlets and outlets**.

### Which 223 class each Brick class is written as

**Show which 223 class each Brick class is written as** lists every Brick class the model uses, how many things have it, and its 223 class. A class with no answer of its own takes the answer of the class it is a kind of: a VAV is written as a Terminal Unit. To answer differently for a class, ask the assistant, or use `plenum s223 set-class` on the host.

### A newer 223 release

Nothing tells Plenum that ASHRAE has published a newer release; someone looks.

1. Download the ontology file, `223p.ttl`, from ASHRAE's 223 data site.
2. Click **Check a newer release** and choose the file. It is read and nothing is loaded.
3. Read what it changes: classes added and removed, and anything it removes that this model names (a medium recorded on a link, a 223 class things are written as).
4. Click **Load this release**, or **Cancel**. Then check your buildings again.

Only an admin loads a release. An operator runs the check. Everyone can read the page.

What a feeds link carries (air, chilled water, steam) is recorded on Mechanical; see that page's Help.
