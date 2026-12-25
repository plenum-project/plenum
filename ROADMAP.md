# Roadmap

Plenum is alpha. This page says what comes next, in rough order, and what
has to be true before it leaves alpha. It is a statement of intent, not a
schedule: the order moves with what the first sites find. What each release
brought is in [`CHANGELOG.md`](CHANGELOG.md); how the plan got here is in
[`docs/plan.md`](docs/plan.md).

## Next

- **An existing historian as a source, the rest of it.** 0.29.0 copies
  past samples from a landing table in the store into point data, and
  0.30.0 takes new samples from a system that already holds them (a sync
  source), each with a file as the example sender. 0.30.1 adds a sender
  that runs inside one historian (`contrib/skyspark-pod`). Next: proposing
  which of its points is which of Plenum's.
- **MQTT, the rest of it.** 0.31.0 subscribes to a site's broker, so any
  system that can publish its points is a source without a module written
  for it. 0.32.0 adds a broker of Plenum's own for a site that has none: a
  standard Mosquitto that Plenum runs, with a login for each device. Next:
  Sparkplug B. The
  contract a polled connector implements is
  [`docs/connector-interface.md`](docs/connector-interface.md).
- **Haystack sources, the rest of it.** 0.34.0 reads the stored history
  of a server that answers the open Haystack protocol, for the points
  that are bound. Next: a backfill of older history, and proposing the
  rebind when a point moved on the server.
- **ASHRAE 223, the rest of it.** 0.36.0 holds Standard 223 beside Brick:
  its ontology from the standard's own file, a 223 class for each Brick
  class, a medium on a feeds link, the export in 223 or in both, and a
  check of a building against 223's rules. 0.39.0 reads a project's
  complete 223 file into a building, with each equipment's inlets and
  outlets and the ducts and pipes between them, holds it, and writes it
  back out. Next: drawing and correcting connections on the page, and
  matching a file's points where it names no BACnet object.
  [`docs/ashrae-223.md`](docs/ashrae-223.md) says what is covered today.
- **Design and simulation tools.** 0.49.0 gives each type of equipment a
  standard set of design facts (capacity, design flows and temperatures,
  motor power), published and written to 223
  ([`docs/design-facts.md`](docs/design-facts.md)). Next: examples that
  hand a tool what it needs from a Plenum, such as measured data to
  calibrate an energy model, or a system model's parameters.
- **An easier first run.** `docker compose up` starts Plenum, Postgres and
  the sample building in containers ([`docs/docker.md`](docs/docker.md)).
  Next: a package on PyPI.
- **More data sources.** Utility data that arrives as files or from a
  utility's own service, and further live sources as sites ask for them.
- **A faster test suite**, so that a contributor's pull request is checked
  in minutes.

## Before Plenum leaves alpha

- It runs at a second site, on buildings and systems its first site does
  not have.
- Upgrading from one release to the next is tested and boring.
- The connector and adapter contracts have been implemented by someone
  other than the maintainers, and have stopped changing.

## Where help is most wanted

- **Connectors** for the building systems you run.
- **Adapters** for the space-management system you run.
- **Corrections to the model** where it does not fit your buildings: open
  an issue and say what your building has that Plenum cannot say.
- **A first install on your own host**, and a note of every step that did
  not work as written.

[`CONTRIBUTING.md`](CONTRIBUTING.md) has the ground rules and the setup.
Before a large change, open an issue so the approach is agreed first.
