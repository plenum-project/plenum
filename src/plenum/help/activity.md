# Activity

Activity says who changed what, and when. It lists every change made to the model and the setup, newest first, whichever way it was made: in the web app, by the agent in Plenum, by an AI assistant connected to Plenum, or from the command line. It changes nothing.

Everyone who signs in can read it. Only an admin sees changes to the setup: users, access tokens, credentials, node tokens and settings.

## Reading it

Each entry is one change as it was made: the time, who made it, how ("through the web app", "through an AI assistant"), and a line for each kind of thing it touched. A line says how many were added, changed or removed and names up to five of them: "3 added: AHU-1, AHU-2, AHU-3", "214 changed: Zone Temp, Supply Air Temp ... and 209 more".

A load of a thousand rows is one entry, not a thousand.

What an assistant does is listed under the person whose access token it used, with "through an AI assistant". The agent in Plenum is listed under whoever asked it.

## Narrowing it

- **Who**: one person's changes.
- **What**: one kind of thing, such as Equipment, Points, Devices or Virtual points. Ask lists the questions asked on the Ask page and the queries run against the analytics store; what came back is not kept.
- **Find a name**: type part of a name and click **Find**. It looks in the names an entry shows, so in a change of more than five things only the first five are found by name.
- **Show everything** takes the three away again.
- **Refresh** reads the list again. The page does not refresh by itself.
- **Show older**, at the foot, brings the next fifty.

An admin also has **Sign-in** under What: who signed in and out, sign-ins that failed and from which address, and password changes. They are shown only when chosen, so that they do not bury the changes.

## What it does not say

- The value before and after. Activity says that AHU-1 was changed, not that its name was "AHU1" before. A point's formula and a Wiki page keep their own history, and a fill or a correction of stored samples can be undone from where it was made.
- Anything from before Plenum 0.26.0. The list begins on the day of that upgrade; the page says the date under its heading.
- Plenum's own work. Samples arriving, the data quality checks finding something, a scheduled job: none of it is a person's change. A finding shows here when someone decides about it. The one exception is automatic cleaning, when it is turned on (Data quality, Rules): each fix Plenum makes by that rule is listed, as done by "Plenum, by rule".
- A reading. Who looked at a page is not kept.
- A proposal, until it is accepted. What was accepted shows as the change it made.

Activity is kept for 400 days.

## The same list elsewhere

`plenum activity` prints it in a shell (`--who`, `--area`, `--find`, `--limit`). An assistant has the `activity` tool: ask it "who changed AHU-3?" or "what did I change today?".
