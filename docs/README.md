# The documents, and the order to read them

An AI assistant reading the repository starts at
[`../AGENTS.md`](../AGENTS.md): the same map, by task.

## To understand what Plenum is

1. [`../README.md`](../README.md) — the idea, what it looks like, a quick start.
   [`tour.md`](tour.md) — every page of the web app, devices and points,
   using it from an agent, the map of the source, the model in brief.
   [`../ROADMAP.md`](../ROADMAP.md) — what comes next.
2. [`architecture.md`](architecture.md) — the three parts (model, ingestion,
   storage) and the rules that keep them apart. Short.
   [`ashrae-223.md`](ashrae-223.md) — ASHRAE Standard 223 beside Brick:
   what Plenum does with it today, what it does not hold yet, and how a
   later release of the standard is taken.
3. [`publish.md`](publish.md) — what a reader of the data foundation gets:
   every published table and why it is shaped that way.
   [`data-quality.md`](data-quality.md) is the design for finding and
   fixing bad point data, and says how much of it is built.
   [`data-integration.md`](data-integration.md) is the design for the
   Data integration page and virtual points, and what was built.
   [`trends.md`](trends.md) is the Trends page: points over time, read
   from the store.
   [`ask.md`](ask.md) is the Ask page: questions answered from the store
   by an agent that only reads, and how it is kept to reading.
   [`diagnostics.md`](diagnostics.md) is the Diagnostics page: how the
   install is keeping up as it grows. [`alerts.md`](alerts.md) is how its
   warnings are sent to a webhook or by email.
   [`activity.md`](activity.md) is the Activity page: who changed what,
   and how the database keeps it.
   [`demo.md`](demo.md) is `plenum demo`: a made-up building for a first
   look at a new install.
   [`docker.md`](docker.md) is the one-command first look: Plenum, its
   database, its data foundation and that building in containers, with
   `docker compose up`.
   [`backup.md`](backup.md) is `plenum backup` and `plenum restore`: what
   is in the file, what is not, and how it is put back.

## To run it

4. [`deploy.md`](deploy.md) — what runs where, what you need, the ports, the
   order. Read before the runbook.
5. [`runbook.md`](runbook.md) — the commands, section by section, and what
   each release needs when upgrading. [`../CHANGELOG.md`](../CHANGELOG.md)
   says what each release brings.
6. The **Help** button on every screen (`src/plenum/help/`) — how each
   screen is used. The agent in the web app reads the same pages, so you can
   ask it.
7. [`connect-an-assistant.md`](connect-an-assistant.md) — connecting an AI
   assistant of any make to Plenum's MCP server: the address, the token,
   and what to type into the client.

   [`design-facts.md`](design-facts.md) lists the design facts each type of
   equipment has, for a tool that reads them.

## To change it

8. [`../CONTRIBUTING.md`](../CONTRIBUTING.md) — the ground rules, setup, the
   checks CI runs.
9. [`connector-interface.md`](connector-interface.md) — the contract a live
   data source implements.
10. [`model-building.md`](model-building.md) and [`operator-workflow.md`](operator-workflow.md)
   — the agent surface (the service layer, the MCP tools) and how an
   operator's work is meant to flow through it.
11. [`../SECURITY.md`](../SECURITY.md) — reporting a vulnerability, and what
    is in scope.

## The record

These are history, kept so that a choice can be traced to its reason. You do
not need to read them to use or change Plenum; search them when you wonder
why something is the way it is.

- [`decisions.md`](decisions.md) — every design decision, dated, with what
  was considered. Long. "The operator" in it is the owner whose buildings
  Plenum was first built against.
- [`plan.md`](plan.md) — the phases as they were planned and how they went,
  including first-use findings. The road to version 1 is at the end.
- [`requirements.md`](requirements.md) — the requirements the first design
  was written against (`N-8` and the like in other documents point here).
