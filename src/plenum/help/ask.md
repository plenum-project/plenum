# Ask

Ask answers questions about the buildings from the data foundation, the database Plenum publishes the model and the point data to. Type a question in plain words. An agent reads the list of the store's tables, writes a query, runs it, and answers in a few sentences. It only reads: it cannot change the model, the store or any setting.

Use it to try an AI agent on your own data: what serves what, which rooms are where, which points ran high, how many of something there are. Anyone who can sign in can use it, viewers included.

## What it needs

- A model. Ask uses the same model connection as the agent panel: a model and its API key from any provider Plenum supports. An admin sets it in Settings, under Model connection. Without one the page says so and nothing can be asked.
- A data foundation with something published in it. Ask reads only what has been published, on the Publish page. A change to the model shows up in Ask once its building is published again. Without a store the page says so.

## Asking

Type in the box at the foot of the page and press **Ask**, or click one of the sample questions. Questions follow on from each other, so "and on Level 2?" works after a question about Level 1. **New conversation** starts again with nothing remembered.

A conversation is kept while you use it, and only for you. It is dropped after an hour without a question, and when the page is reloaded or Plenum restarts. Nothing is saved.

## What each answer shows

Under the answer, every query the agent ran:

- the rows that came back, as a table; **Download CSV** saves them;
- a chart, when the rows are numbers over time (a line) or numbers by name (bars); **Show table** and **Show chart** switch between the two;
- **Show query**, the SQL itself, so you can check what the answer was worked out from.

Times are in UTC.

## Limits

Each query stops after 30 seconds, returns at most 1,000 rows (the answer says when there were more), and may read at most 100 million rows. A query that is stopped says why; ask for less (one building, a shorter time range).

Ask refuses, before anything is sent, a query that would write, change a setting, read another database in the store, or reach outside it.

## What it can and cannot answer

- The model as published: buildings, rooms, equipment, meters, what serves what, zones and loops, and every point with its unit.
- Devices: which ones a building has, their addresses, and which rooms each serves. Not whether a device is online: Ask can say when a value last came from it.
- Point data: every sample the store holds, with any fill or exclusion a person made.
- Alarms: the store keeps no list of alarms. Each sample carries the device's own flags (in alarm, fault, overridden, out of service), and that is what Ask can read.
- Not in the store: who changed what in Plenum (Activity), Plenum's settings, and anything not yet published.

Every question and every query is listed in Activity under the person who asked. What came back is not kept.
