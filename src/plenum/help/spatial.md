# Spatial

This is the tree of what you own: the owner at the top, then sites, buildings, levels and rooms. Select something to read it on the right, and act on it from the bar above its details.

This screen is spatial facts only. Equipment, and what feeds a room, are in Mechanical; meters are in Utilities.

## Facts

Select a location to see its facts: its address, area, year built, and any your site added. Click a value to change it. A value that is a web address (starting `https://` or `http://`) shows as a link that opens in a new tab; nothing else becomes a link.

## Hide a building

Load every building you have, then keep the ones you are not working on out of the way.

- Select a building and click **Hide**. It leaves the tree and the building lists on the other screens.
- A hidden building is still in the model, with its levels, rooms, equipment and meters. It is exported and published like any other building. Hiding changes what you see, nothing else.
- When every building in a site is hidden, the site is hidden too. Show one of its buildings and the site comes back.
- **Show hidden (n)**, above the tree, brings the hidden buildings into view, dimmed and marked *hidden*. Select one and click **Show** to bring it back for good.
- Only a building is hidden or shown. To take something out of the model, use **Remove**.
- A load can hide the buildings it makes: ask the agent to load the file with the new buildings hidden. Buildings already there keep their setting.
- Typing a hidden building's name, code or alias still finds it.

## Alias: a building's other names

A building often goes by more than one name: its construction name, an abbreviation, what it was called before it was renamed.

- Select a building. Under **Alias**, click **Add**, type the name, and click **Add**. Add as many as it has.
- Click the × on an alias to take it off.
- An alias finds the building wherever you give a building by name, in any mix of capitals.
- The building still shows under its one name. To change that name, use **Rename**.
- Two buildings can have the same alias. Plenum says so when you add the second, and then asks which one you mean when you use it.
- In Spatial, aliases are for buildings. An equipment takes aliases in Mechanical, and a meter in Utilities.

## A location the source stopped listing

When a file is loaded as the list for a site or a building, Plenum compares it with what that source listed before. A location that was listed and is not in the file is marked "no longer listed". The mark is a question, not a change: nothing is hidden, removed or retired, and the location keeps everything under it.

The question holds that place's spatial area back from publishing until it is answered. It shows on **Home** under Needs attention as "location the source stopped listing, not yet reviewed". There are two answers:

- **It is still there.** The file was not the whole list. Ask the assistant to review the missing locations as still there; it takes the marks off and records who said so and why. Each mark knows which load set it, so "undo what load 47 marked" is one request.
- **It is gone.** Remove the location. A removed location is kept, out of view, and no longer counts as unreviewed.

A later load that lists the location again takes the mark off by itself.

To add or update only some of what is there, such as one new building of a site, tell the assistant the file is an addition (it loads it as `partial`). What the file holds is added and updated, and nothing it leaves out is marked. A one-building file loaded as a building list marks every other building of the site, because the list says they are not there; loading it into the site does the same. The dry run says so first, with the names, before anything is written.
