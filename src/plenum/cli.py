"""Plenum GDF, the Grounded Data Foundation for Buildings.

Command line: a front on `plenum.ops`, no logic of its own.

`plenum --help` lists every command, and `plenum COMMAND --help` its options.
The usual first ones: migrate, brick-load, load-locations, status, user add, web.

Every command takes `--json` to print the operation's result as the MCP
server would return it. Loads write by default here (a person typed the
command) and take `--dry-run`; the ops functions themselves default to a
dry run, which is what an agent gets.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import sys
import time
from pathlib import Path

import psycopg

from plenum import __version__, ops
from plenum.db import acting, connect
from plenum.ops import activity as activity_ops
from plenum.ops import alerts as alerts_ops
from plenum.ops import credentials as credential_ops
from plenum.ops import diagnostics as diagnostics_ops
from plenum.ops import publish as publish_ops
from plenum.ops import quality as quality_ops
from plenum.ops import quality_auto as quality_auto_ops
from plenum.ops import quality_checks as quality_checks_ops
from plenum.ops import quality_fix as quality_fix_ops
from plenum.ops import quality_rules as quality_rules_ops
from plenum.ops import sampling as sampling_ops
from plenum.ops import stream as stream_ops
from plenum.ops import upgrade as upgrade_ops
from plenum.ops import users as user_ops
from plenum.ops import virtual_calc as virtual_calc_ops
from plenum.ops.results import Result
from plenum.ops.shown import with_building

# an optional dependency's import name -> the extra that installs it (pyproject.toml)
_EXTRA_FOR_MODULE = {
    "brickschema": "brick",
    "bacpypes3": "bacnet",
    "requests": "distech",
    "modbus_tk": "modbus",
    "openpyxl": "xlsx",
}


def _emit(args: argparse.Namespace, result: Result, text: str, errors: list[str] = ()) -> None:
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return
    if errors and getattr(result, "ok", True) is False:
        # A refused write: say so, and not the line that describes success.
        print("refused — nothing was changed:", file=sys.stderr)
    else:
        print(text)
    for line in errors:
        print("  " + line, file=sys.stderr)


def cmd_migrate(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.migrate(conn)
    text = "applied: " + (", ".join(r.applied) if r.applied else "nothing (up to date)")
    if r.brick_refreshed:
        text += f"\nBrick worked out again: {r.brick_refreshed}"
    _emit(args, r, text)
    if r.brick_problem and not args.json:
        print(
            "Brick was not worked out again (the migrations above stand): " + r.brick_problem,
            file=sys.stderr,
        )
    return 0


def cmd_brick_load(args: argparse.Namespace) -> int:
    from plenum.brick.load import RefreshError

    with connect(args.database_url) as conn:
        try:
            r = ops.brick_load(conn, args.file, packaged=args.packaged)
        except (RefreshError, FileNotFoundError, ValueError) as exc:
            print(f"Brick was not loaded: {exc}", file=sys.stderr)
            return 1
    _emit(
        args,
        r,
        ("Worked out again: " if r.refreshed else "")
        + f"Brick {r.brick_version} from {r.source}: {r.classes} classes "
        f"({r.deprecated} deprecated), {r.subclass_edges} subclass edges",
    )
    return 0


def _upgrade_lines(s: dict) -> list[str]:
    """What a release changes for the model, a line a kind."""
    c = s["classes"]
    lines = [
        f"Brick {s['version']} ({s['source']}) against {s['was']}",
        f"  classes: {c['after']} ({c['added']} added, {c['removed']} gone, "
        f"{c['newly_deprecated']} newly deprecated)",
        f"  findings: {s['before']['violations']} violation(s) now, "
        f"{s['after']['violations']} under this release",
    ]
    for m in s["model_classes"]:
        to = f", use {m['replaced_by']}" if m["replaced_by"] else ""
        lines.append(f"  {m['change']}: {m['curie']} ({m['entities']} in the model{to})")
    for f in s["new_findings"]:
        lines.append(f"  new {f['severity']}: {f['said']}")
    for f in s["resolved_findings"]:
        lines.append(f"  no longer reported: {f['said']}")
    for d in s["stale"]:
        lines.append(f"  approved, no longer reported: {d['said']} ({d['reason']})")
    for w in s["reworded"]:
        d = w["deviation"]
        lines.append(f"  approved, rule reworded: {d['said']} ({d['reason']})")
        lines.append(f"      was: {w['was']}")
        lines.append(f"      now: {w['now']}")
    return lines


def cmd_brick_upgrade(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        if args.discard:
            r = ops.brick_upgrade_discard(conn)
            _emit(args, r, "; ".join(r.notes))
            return 0
        if args.file:
            raw = Path(args.file).read_bytes()
            r = ops.brick_upgrade_check(conn, raw, Path(args.file).name, args.by or _cli_actor())
            if r.ok and args.commit:
                sha = r.summary["sha256"]
                checked = r.summary
                r = ops.brick_upgrade_load(conn, args.by or _cli_actor(), sha)
                r.summary = r.summary or checked
        elif args.commit:
            r = ops.brick_upgrade_load(conn, args.by or _cli_actor())
        else:
            info = ops.brick_release(conn)
            lines = [f"in use: {info.brick} ({info.classes} classes, {info.deprecated} deprecated)"]
            for m in info.deprecated_in_use:
                to = f", use {m.replaced_by}" if m.replaced_by else ""
                lines.append(f"  deprecated: {m.curie} ({m.entities} in the model{to})")
            if info.pending:
                lines.append("checked, not loaded (load it with --commit):")
                lines += _upgrade_lines(info.pending["summary"])
            _emit(args, info, "\n".join(lines))
            return 0
    lines = _upgrade_lines(r.summary) if r.summary else []
    if r.ok:
        lines.append(
            "loaded: run `plenum validate-brick`"
            if r.committed
            else "checked, not loaded: load it with `plenum brick-upgrade --commit`"
        )
    _emit(args, r, "\n".join(lines), r.problems)
    return 0 if r.ok else 1


def cmd_load_locations(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.load_locations(
            conn,
            args.file,
            mapping=args.mapping,
            source=args.source,
            commit=not args.dry_run,
            under=args.under,
        )
    head = f"run {r.run_id}" if r.committed else "dry run (nothing written)"
    text = (
        f"{head}: created {r.created}, updated {r.updated}, unchanged {r.unchanged}, "
        f"reinstated {r.reinstated}, missing {len(r.missing)}; "
        f"{r.locations.have} of {r.locations.population} locations have their parent"
        + (f"; collections {r.collections} ({r.memberships} members)" if r.collections else "")
        + (f"; into {r.under}" if r.under else "")
    )
    for n in r.notes:
        text += f"\n  {n}"
    for m in r.missing:
        text += (
            f"\n  missing since {m.missing_since:%Y-%m-%d}: {m.external_id}  {m.name}  ({m.curie})"
        )
    errors = list(r.problems)
    if r.unknown_classes:
        errors.append("(run `plenum brick-load` if the class exists in the Brick release)")
    _emit(args, r, text, errors)
    return 0 if r.ok else 1


def cmd_load_attributes(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.load_attributes(conn, args.file, args.mapping, commit=not args.dry_run)
    head = f"run {r.run_id}" if r.committed else "dry run (nothing written)"
    text = (
        f"{head}: matched {r.rows.have} of {r.rows.population} rows, attributes {r.attributes}, "
        f"identifiers {r.identifiers_added}, unmatched {len(r.unmatched)}"
    )
    if args.json:
        _emit(args, r, text, r.problems)
    else:
        # The rows that matched are loaded; the ones that did not are named.
        # Before 0.26.0 this printed "refused: nothing was changed" over a
        # load that had been written (the Activity page showed it had).
        print(text)
        for line in r.problems:
            print("  " + line, file=sys.stderr)
    return 0


def cmd_export_brick(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.export_brick(conn, args.out, base=args.base, s223=args.s223)
    _emit(args, r, f"wrote {r.triples} triples to {r.path}")
    return 0


def cmd_s223(args: argparse.Namespace) -> int:
    """ASHRAE 223 beside Brick: the release, the Brick-to-223 classes, the
    mediums, the check of a building and the export."""
    try:
        return _s223(args)
    except ValueError as e:  # a name that matches nothing, or more than one thing
        print(f"plenum s223 {args.action}: {e}", file=sys.stderr)
        return 1


def _s223(args: argparse.Namespace) -> int:
    a = args.action
    with connect(args.database_url) as conn:
        if a == "release":
            r = ops.s223_release(conn)
            fam = ", ".join(f"{n} {f}" for f, n in r.by_family.items())
            text = (
                f"{r.release}\n  {r.classes} classes: {fam}\n"
                f"  {r.crosswalk} Brick classes have a 223 class ({r.own} set here)\n  the 223 "
                + ("check can run" if r.validator else "check needs the s223 extra installed")
            )
            _emit(args, r, text)
            return 0
        if a == "load":
            r = ops.s223_load(conn, file=args.file, by=_cli_actor(), commit=args.commit)
            lines = []
            if r.summary:
                m = r.summary
                lines.append(f"{m['release']} against {m['was']}")
                lines.append(
                    f"  {m['classes']} classes ({len(m['added'])} added, "
                    f"{len(m['removed'])} removed)"
                )
                for x in m["mediums_in_use_removed"]:
                    lines.append(f"  removed, on {x['links']} link(s): medium {x['medium']}")
                for x in m["classes_in_use_removed"]:
                    lines.append(f"  removed, in use: {x['brick']} is written as {x['s223']}")
                lines.append(
                    "loaded" if r.committed else "read, not loaded (load it with --commit)"
                )
            _emit(args, r, "\n".join(lines + r.notes), r.problems)
            return 0 if r.ok else 1
        if a == "crosswalk":
            r = ops.s223_crosswalk(conn, args.q)
            lines = [f"against {r.release}"]
            for x in r.rows:
                how = " (set here)" if x.own else f" (as {x.via})" if x.via else ""
                to = f"s223:{x.s223}" if x.s223 else "no 223 class"
                lines.append(f"  {x.entities:>6}  {x.brick} -> {to}{how}")
            _emit(args, r, "\n".join(lines))
            return 0
        if a == "set-class":
            r = ops.set_s223_class(
                conn,
                args.brick_class,
                args.s223_class,
                clear=args.clear,
                by=_cli_actor(),
                note=args.note,
                commit=not args.dry_run,
            )
            text = (
                f"{r.brick}: {r.before or 'no 223 class'} -> {r.after or 'no 223 class'} "
                f"({r.entities} things) [{'written' if r.committed else 'dry run'}]"
            )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "mediums":
            r = ops.s223_mediums(conn, args.q)
            lines = [f"{m.id:<34} {m.label}" for m in r.mediums]
            _emit(args, r, "\n".join(lines))
            return 0
        if a == "check":
            r = ops.s223_check(conn, args.building, by=_cli_actor(), keep=not args.no_keep)
            if r.problems:
                _emit(args, r, "", r.problems)
                return 1
            lines = [
                f"{r.building} against {r.release}: {r.statements} statements, {r.seconds} s",
                f"  {r.broken} fail the standard, {r.missing} missing info, "
                f"{r.warnings} warning(s); {r.untyped} thing(s) with no 223 class",
            ]
            for g in r.groups:
                what = "missing info" if g["kind"] == "missing" else g["severity"]
                lines.append(f"  {g['count']:>6}  {what}: {g['message']}")
            _emit(args, r, "\n".join(lines))
            return 0 if r.ok else 1
        if a == "import":
            r = ops.s223_import(
                conn,
                args.building,
                file=args.file,
                by=_cli_actor(),
                commit=args.commit,
                check=args.check,
                sample=args.sample,
            )
            lines = ops.import_in_words(r)
            if lines and not r.committed:
                lines.append("(dry run; --commit to read it in)")
            _emit(args, r, "\n".join(lines), r.problems + r.notes)
            return 0 if r.ok else 1
        if a == "imports":
            r = ops.s223_imports(conn, args.building)
            lines = [
                f"{i.import_id}  {i.loaded_at:%Y-%m-%d}  {i.building}: {i.source}, "
                f"{i.summary.get('statements', 0)} statements, by {i.loaded_by or 'unknown'}"
                for i in r.imports
            ]
            _emit(args, r, "\n".join(lines) or "no 223 file has been read in")
            return 0
        if a == "remove-import":
            r = ops.s223_import_remove(conn, args.id, by=_cli_actor(), commit=args.commit)
            if r.problems:
                _emit(args, r, "", r.problems)
                return 1
            took = ", ".join(f"{n} {k}" for k, n in r.removed.items() if n) or "nothing"
            verb = "took out" if r.committed else "would take out"
            text = f"{r.source} ({r.building}): {verb} {took}"
            _emit(args, r, text + ("" if r.committed else "\n(dry run; --commit to do it)"), r.left)
            return 0
        if a == "connections":
            r = ops.s223_connections(conn, args.equipment)
            lines = [f"{r.name}: {len(r.points)} connection point(s)"]
            for p in r.points:
                way = {"in": "inlet", "out": "outlet", "both": "two-way"}[p["direction"]]
                ends = ", ".join(e["name"] for e in p["ends"]) or "nothing"
                via = f" by {p['connection']['name']}" if p["connection"] else ""
                lines.append(
                    f"  {way:<7} {p['name']}  {p['medium_label'] or 'no medium said'}: "
                    f"joined to {ends}{via}"
                )
            _emit(args, r, "\n".join(lines))
            return 0
        r = ops.export_223(
            conn, args.out, base=args.base, building=args.building, as_read=args.as_read
        )
        _emit(
            args,
            r,
            f"wrote {r.triples} triples to {r.path} ({r.typed} things with a 223 class, "
            f"{r.untyped} without)",
        )
        return 0


def cmd_validate_brick(args: argparse.Namespace) -> int:
    try:
        with connect(args.database_url) as conn:
            r = ops.validate_brick(conn, file=args.file, base=args.base)
    except psycopg.OperationalError:
        if not args.file:
            raise
        # a Turtle file can be checked with no database: against the packaged Brick
        r = ops.validate_brick(file=args.file, base=args.base)
    text = f"{len(r.violations)} violation(s), {len(r.warnings)} warning(s), against {r.brick}"
    if r.deviations:
        text += f"\n{len(r.deviations)} approved deviation(s):"
        for d in r.deviations:
            text += f"\n  {d.said} — {d.reason} ({d.approved_by}, {d.approved_at:%Y-%m-%d})"
    if r.stale:
        text += f"\n{len(r.stale)} approved deviation(s) the check no longer reports:"
        for d in r.stale:
            text += f"\n  {d.said} ({d.id})"
    if args.json:
        _emit(args, r, text)
    else:
        # a check that finds violations is a finding, not a refused write
        print(text)
        for block in (*r.warnings, *r.violations):
            print("  " + block, file=sys.stderr)
    return 0 if r.ok else 1


def cmd_too_general(args: argparse.Namespace) -> int:
    """Points whose class says less than their names do (0.42.0)."""
    with connect(args.database_url) as conn:
        r = ops.too_general(conn, args.building)
    counts = ", ".join(f"{n} {k}" for k, n in r.by_kind.items()) or "none"
    lines = [f"{r.checked} point(s) checked: {counts}"]
    for f in r.findings:
        hint = f" -> {f.suggest}" if f.suggest else ""
        lines.append(f"  {f.owner}: {f.point} [{f.device_name or '-'}] {f.kind}: {f.says}{hint}")
    _emit(args, r, "\n".join(lines), r.problems)
    return 0 if r.ok else 1


def cmd_setpoints(args: argparse.Namespace) -> int:
    """Which sensor each setpoint is for (0.44.0): list what needs a link, list
    the links made (0.45.3), make one, or take one away."""
    kw = {"by": args.by, "commit": args.commit} if args.action != "list" else {}
    with connect(args.database_url) as conn:
        if args.action == "list":
            r = ops.setpoints_to_link(conn, args.building)
            lines = [f"{r.checked} setpoint(s), {r.linked} linked, {len(r.findings)} to link"]
            for f in r.findings:
                hint = f" -> {f.suggest['name']}" if f.suggest else ""
                names = ", ".join(c["name"] for c in f.candidates)
                lines.append(f"  {f.owner}: {f.point} (one of: {names}){hint}")
            _emit(args, r, "\n".join(lines), r.problems)
            return 0 if r.ok else 1
        if args.action == "links":
            k = ops.setpoint_links(conn, args.building)
            lines = [f"{len(k.links)} setpoint(s) linked"]
            for x in k.links:
                on = f"{x['sensor_owner']}: " if x["sensor_owner"] != x["owner"] else ""
                lines.append(f"  {x['owner']}: {x['setpoint']} -> {on}{x['sensor']}")
            _emit(args, k, "\n".join(lines), k.problems)
            return 0 if k.ok else 1
        if args.action == "link":
            if not args.sensor:
                print("link needs --sensor", file=sys.stderr)
                return 2
            m = ops.link_setpoints(conn, [{"setpoint": args.setpoint, "sensor": args.sensor}], **kw)
            verb = "committed" if m.committed else "dry run (add --commit)"
            lines = [f"{x['setpoint']} is for {x['sensor']}" for x in m.linked]
            _emit(args, m, "; ".join(lines) + f" [{verb}]", m.problems)
            return 0 if m.ok else 1
        r = ops.unlink_setpoint(conn, args.setpoint, **kw)
        verb = "committed" if r.committed else "dry run (add --commit)"
        _emit(args, r, f"unlinked {args.setpoint}: {r.before} [{verb}]", r.problems)
        return 0 if r.ok else 1


def _deviation_line(d) -> str:
    where = f" [{d.subject.building}]" if d.subject.building else ""
    line = f"{d.id}  {d.said}{where}\n    {d.reason} — {d.approved_by}, {d.approved_at:%Y-%m-%d}"
    if d.revoked_at:
        line += f"; revoked by {d.revoked_by}, {d.revoked_at:%Y-%m-%d}"
    return line


def cmd_deviations(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        if args.action == "approve":
            if not args.subject:
                print("approve needs the entity the finding is about", file=sys.stderr)
                return 2
            finding = {"subject": args.subject, "path": args.path or "", "object": args.object}
            r = ops.approve_deviations(
                conn, [finding], args.reason or "", args.by or "", commit=not args.dry_run
            )
        elif args.action == "revoke":
            if not args.subject:
                print("revoke needs the deviation's id", file=sys.stderr)
                return 2
            r = ops.revoke_deviation(conn, args.subject, args.by or "", commit=not args.dry_run)
        else:
            listed = ops.deviations(conn, revoked=args.revoked)
            lines = [_deviation_line(d) for d in (*listed.deviations, *listed.revoked)]
            _emit(args, listed, "\n".join(lines) or "no approved deviations from Brick")
            return 0
    done = "approved" if args.action == "approve" else "revoked"
    head = done if r.committed else f"dry run — would be {done}"
    lines = [_deviation_line(d) for d in r.deviations] or ["(already approved: nothing to add)"]
    _emit(args, r, head + ":\n" + "\n".join(lines), r.problems)
    return 0 if r.ok else 1


def cmd_status(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.status(conn)
    lines = [f"{c.entities:>8}  {c.curie}" for c in r.by_class]
    lines.append(f"{r.roots:>8}  location(s) with no parent")
    lines.append(f"{r.missing_from_source:>8}  location(s) no longer listed by their source")
    if r.migrations_pending:
        lines.append(f"pending migrations: {', '.join(r.migrations_pending)}")
    if r.simulated_values:
        lines.append("the sample building's values are simulated (plenum demo values)")
    _emit(args, r, "\n".join(lines))
    return 0


def cmd_activity(args: argparse.Namespace) -> int:
    """Who changed what, newest first: the Activity page, from a shell. On
    the host everything is shown, the setup and sign-ins included."""
    with connect(args.database_url) as conn:
        r = activity_ops.activity(
            conn,
            admin=True,
            before=args.before,
            who=args.who,
            area=args.area,
            q=args.find,
            limit=args.limit,
        )
    out = []
    for e in r.entries:
        how = f" through {e.via}" if e.via else ""
        out.append(f"{e.at.astimezone():%Y-%m-%d %H:%M}  {e.who}{how}")
        out += [f"    {ln.area}: {ln.text}" for ln in e.lines]
    if not out:
        out.append("Nothing was changed, or nothing matches.")
    if r.older:
        out.append(f"Older: plenum activity --before {r.older}")
    _emit(args, r, "\n".join(out))
    return 0


def _alerts(args: argparse.Namespace, conn) -> int:
    """`plenum diagnostics alerts`: where warnings are sent and the last ones;
    `--test` sends a test to each place."""
    if args.test:
        t = alerts_ops.test()
        _emit(args, t, f"test sent to: {', '.join(t.sent_to)}" if t.sent_to else "", t.problems)
        return 0 if t.ok else 1
    a = alerts_ops.alerts(conn)
    out = [
        f"webhook: {a.webhook or 'not set'}",
        f"email:   {', '.join(a.email_to) or 'nobody'}"
        + (f" through {a.email_by}" if a.email_by else ""),
    ]
    if not a.webhook and not a.email_by:
        out.append("Nowhere to send to: set it on the Diagnostics page (Alerts), or in plenum.env.")
    out.append("")
    out += [
        f"{r.first_seen:%Y-%m-%d %H:%M}  {r.state:<8}  {r.text}  [{r.told}]"
        + (f"  ({r.error})" if r.error else "")
        for r in a.recent
    ] or ["No alerts yet."]
    _emit(args, a, "\n".join(out), a.problems)
    return 0


def cmd_diagnostics(args: argparse.Namespace) -> int:
    """How the install is keeping up: the Diagnostics page's figures and
    warnings, from a shell. `collect` takes one minute's figures by hand
    (plenum-web does it by itself); `line` moves a warning line."""
    with connect(args.database_url) as conn:
        if args.action == "collect":
            c = diagnostics_ops.collect(conn)
            text = (
                "another collection took this minute's figures"
                if c.busy
                else f"{c.figures} figures kept"
            )
            _emit(args, c, text, c.problems)
            return 0 if c.ok else 1
        if args.action == "line":
            value = None if args.value.lower() == "default" else float(args.value)
            ln = diagnostics_ops.set_line(conn, args.key, value)
            _emit(args, ln, f"{ln.key}: {ln.value:g}" if ln.ok else "", ln.problems)
            return 0 if ln.ok else 1
        if args.action == "alerts":
            return _alerts(args, conn)
        r = diagnostics_ops.report(conn, "long" if args.long else "recent")
    out = [f"Plenum {r.version}"]
    if r.collected_at is None:
        out.append(
            "No figures in the last five minutes: plenum-web takes them while it runs "
            "(or `plenum diagnostics collect`)."
        )
    out.append(
        "\n".join(["WARNINGS"] + [f"  {w.text}" for w in r.warnings])
        if r.warnings
        else "No warnings."
    )
    for section in r.sections:
        out.append("")
        out.append(section.title.upper())
        for group in section.groups:
            if group.title:
                out.append(f"  {group.title}" + (f": {group.note}" if group.note else ""))
            for block in group.blocks:
                head = f"    {block.title}: " if block.title else "    "
                rows = [f"{x.label} {x.text}" + (" (!)" if x.warn else "") for x in block.rows]
                if rows:
                    out.append(head + "; ".join(rows))
                if block.table:
                    for row in block.table.rows:
                        out.append("    " + "  ".join(row))
    out.append("")
    out.append("WARNING LINES")
    for ln in r.lines:
        moved = "" if ln.value == ln.default else f" (Plenum's own: {ln.default:g})"
        out.append(f"  {ln.key:<12} {ln.label}: {ln.value:g} {ln.unit}{moved}")
    _emit(args, r, "\n".join(out))
    return 1 if r.warnings else 0


def cmd_wiki(args: argparse.Namespace) -> int:
    """A building's wiki page from a shell: list, show, set from a file."""
    with connect(args.database_url) as conn:
        if args.action == "list":
            r = ops.wiki(conn, hidden=args.all)
            pages = [b for b in r.buildings if b.has_page or args.all]
            lines = [
                f"{b.name} ({b.code or '-'}): "
                + (
                    f"revision {b.revision}, {b.chars:,} characters, by {b.updated_by or '?'}"
                    if b.has_page
                    else "no page"
                )
                for b in pages
            ]
            _emit(args, r, "\n".join(lines) or "no building has a wiki page")
            return 0
        if args.action == "show":
            r = ops.wiki(conn, args.building, revision=args.revision)
            if r.ok and r.text is None:
                text = f"{r.building.name} has no wiki page"
            else:
                text = r.text or ""
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        body = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
        e = ops.set_wiki(
            conn, args.building, body, by=_cli_actor(), note=args.note, commit=args.commit
        )
        if e.problems:
            text = ""
        elif not e.changed:
            text = e.notes[0]
        else:
            text = (
                f"{'saved' if e.committed else 'would save'} {e.target.name}'s page: "
                f"{e.before['chars']:,} -> {e.after['chars']:,} characters"
                + ("" if e.committed else "\n(dry run; --commit to save)")
            )
        _emit(args, e, text, e.problems)
        return 0 if e.ok else 1


def _when(t) -> str:
    return t.strftime("%Y-%m-%d %H:%M") + " UTC" if t else "never"


# The least the virtual points and the checks each get after a send that
# took the run's whole time: enough for the few minutes of samples a run
# brings, so that they are never left out for good (0.45.3).
_AFTER_FLOOR = 10.0


def _left(args: argparse.Namespace, began: float, most: float, keep: float = 0.0) -> float:
    """The seconds a step after the send may work: `most`, or what is left of
    the run's whole time (`--total-seconds`, under the timer's five minutes),
    less `keep` for a step after it, and never under `_AFTER_FLOOR`."""
    left = args.total_seconds - (time.monotonic() - began) - keep
    return max(_AFTER_FLOOR, min(most, left))


def _quality_lines(q) -> str:
    if q.busy:
        return "data quality: another run is at work"
    lines = [
        f"data quality, {b.name}: "
        + (
            f"NOT CHECKED: {b.error}"
            if b.error
            else f"{b.points} points checked through {_when(b.checked_through)}, "
            f"{b.found} new findings"
            + (f", {b.cleared} cleared (samples arrived late)" if b.cleared else "")
            + (f", {b.cleaned} cleaned by rule" if b.cleaned else "")
            + ("" if b.caught_up else "; more to check, the next run goes on")
        )
        if b.reached
        else f"data quality, {b.name}: not reached in this run's time; the next run takes it first"
        for b in q.buildings
    ]
    return "\n".join(lines) or "data quality: no building's point data is streaming"


KIND_WORDS = quality_ops.KIND_WORDS


def cmd_quality(args: argparse.Namespace) -> int:
    """Data quality: what the checks found, device health, an older range."""
    with connect(args.database_url) as conn:
        a = args.action
        if a == "run":
            q = quality_ops.run(conn, budget_s=args.seconds)
            _emit(args, q, _quality_lines(q), q.problems)
            return 0 if q.ok else 1
        if a == "buildings":
            w = quality_ops.waiting(conn)
            lines = [
                f"{b.waiting:>6,} waiting  "
                + (f"{b.site} > " if b.site else "")
                + b.name
                + (f"  [{b.critical:,} critical]" if b.critical else "")
                + (f"  [{b.now:,} still going on]" if b.now else "")
                + ("" if b.checked_through else "  (not checked yet)")
                + ("" if b.streaming else "  (not streaming)")
                + (f"  (last run failed: {b.last_error})" if b.last_error else "")
                for b in w.buildings
            ]
            if lines:
                lines.append(
                    f"{w.waiting:,} waiting in {w.with_some:,} of {len(w.buildings):,} buildings"
                    " (the last 7 days); plenum quality list BUILDING for one of them"
                )
            _emit(args, w, "\n".join(lines) or "no building's point data has streamed yet")
            return 0
        if a == "health":
            h = quality_ops.device_health(conn, args.building)
            lines = [
                f"{d.health.colour:<6} {d.label}: "
                + (
                    "nothing was due"
                    if d.health.delivery is None
                    else f"delivery {d.health.delivery}%, data "
                    + ("-" if d.health.data is None else f"{d.health.data}%")
                )
                + f"  [{d.points} points"
                + (f", {d.now} findings now" if d.now else "")
                + "]"
                for d in h.devices
            ]
            _emit(args, h, "\n".join(lines) or "no device has points in the store")
            return 0
        if a == "check":
            r = quality_ops.check_range(
                conn,
                args.building,
                args.start,
                args.end,
                point=args.point,
                budget_s=None,
                commit=args.commit,
            )
            text = ""
            if r.ok:
                text = (
                    f"{r.target.name}: {r.points} points, {_when(r.start)} to {_when(r.end)}: "
                    + (
                        f"{r.found} new findings"
                        if r.committed
                        else "would be put through the checks (dry run; --commit to do it)"
                    )
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a in ("preview", "fill"):
            series = None
            if args.file:
                try:
                    with open(args.file, encoding="utf-8-sig") as fh:
                        series = quality_fix_ops.read_series(fh.read(), args.tz)
                except (OSError, ValueError) as exc:
                    print(f"{args.file}: {exc}", file=sys.stderr)
                    return 1
        if a == "preview":
            p = quality_fix_ops.preview(
                conn,
                args.id,
                value=args.value,
                other=args.other,
                similar=args.similar,
                series=series,
            )
            lines = []
            if p.ok:
                lines.append(f"{p.point}: {p.note}")
                for m in p.methods:
                    if m.usable:
                        said = f"{m.first:g}" if m.first == m.last else f"{m.first:g} to {m.last:g}"
                        said += f" {p.unit}" if p.unit else ""
                    else:
                        said = f"not here: {m.why_not}"
                    star = "  (Plenum would start with this)" if m.suggested else ""
                    star = "  (the way to look at first here)" if m.hint else star
                    lines.append(f"  {m.method:<7} {m.words:<22} {said}{star}")
                for o in p.others:
                    use = "" if o.usable else "  (not close enough)"
                    here = "  <- used" if o.point_id == p.other else ""
                    lines.append(
                        f"  moves with it: {o.match:.2f}  {o.point}  {o.point_id}{use}{here}"
                    )
            _emit(args, p, "\n".join(lines), p.problems)
            return 0 if p.ok else 1
        if a == "fill":
            r = quality_fix_ops.fill(
                conn,
                args.id,
                args.method,
                value=args.value,
                note=args.note,
                by=_cli_actor(),
                commit=args.commit,
                other=args.other,
                series=series,
                source=os.path.basename(args.file) if args.file else None,
            )
            text = ""
            if r.ok:
                text = f"{r.point}: {r.words}. {r.note}" + (
                    f"\nto undo it: plenum quality undo {r.correction} --commit"
                    if r.committed
                    else "\n(dry run; --commit to do it)"
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "fill-all":
            r = quality_fix_ops.fill_suggested(
                conn,
                ids=args.ids or None,
                building=args.building,
                since=args.since,
                until=args.until,
                kind=args.kind,
                note=args.note,
                by=_cli_actor(),
                commit=args.commit,
                include_critical=args.include_critical,
            )
            text = ""
            if r.ok or r.findings:
                text = r.note + (
                    f"\nto undo it all: plenum quality undo {r.batch} --batch --commit"
                    if r.committed
                    else "\n(dry run; --commit to do it)"
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "undo":
            r = quality_fix_ops.undo(
                conn,
                correction_id=None if args.finding or args.batch else args.id,
                finding_id=args.id if args.finding else None,
                batch=args.id if args.batch else None,
                by=_cli_actor(),
                commit=args.commit,
            )
            text = ""
            if r.ok:
                n = f"{r.corrections} correction{'' if r.corrections == 1 else 's'}"
                text = (
                    f"{n} undone ({r.samples:,} samples). {r.note}"
                    if r.committed
                    else f"would undo {n} ({r.samples:,} samples)\n(dry run; --commit to do it)"
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "history":
            h = quality_fix_ops.corrections(conn, args.building)
            lines = []
            for c in h.corrections:
                state = {
                    "done": "",
                    "undone": f"  [undone by {c.undone_by or 'someone'}]",
                    "writing": "  [did not finish: undo it]",
                    "failed": "  [failed: undo it]",
                }[c.state]
                lines.append(
                    f"{c.made_at:%Y-%m-%d %H:%M}  {c.point}: {c.words}, {c.samples:,} "
                    f"sample{'' if c.samples == 1 else 's'} "
                    f"{'added' if c.added else 'replaced' if c.outcome == 'fill' else 'excluded'}"
                    f", {c.first_ts:%Y-%m-%d %H:%M} to {c.last_ts:%Y-%m-%d %H:%M} UTC, "
                    f"by {c.made_by or 'someone'}{state}\n    {c.id}"
                )
            for b in h.batches:
                state = (
                    ""
                    if b.live == b.findings
                    else f"  [undone by {b.undone_by or 'someone'}]"
                    if not b.live
                    else f"  [{b.findings - b.live} of them undone]"
                ) + ("  [some did not finish: undo it]" if b.unfinished else "")
                lines.append(
                    f"{b.made_at:%Y-%m-%d %H:%M}  {b.words}, "
                    f"{b.first_ts:%Y-%m-%d %H:%M} to {b.last_ts:%Y-%m-%d %H:%M} UTC, "
                    f"by {b.made_by or 'someone'}{state}\n    {b.id}  (undo with --batch)"
                )
            lines.sort(reverse=True)
            _emit(args, h, "\n".join(lines) or "no corrections yet", h.problems)
            return 0 if h.ok else 1
        if a == "decide":
            r = quality_ops.decide(
                conn,
                args.ids,
                args.outcome,
                note=args.note,
                again=args.again,
                by=_cli_actor(),
                commit=args.commit,
            )
            text = ""
            if r.ok:
                text = (
                    f"{'' if r.committed else 'would set: '}{r.decided} "
                    f"finding{'' if r.decided == 1 else 's'}: {r.outcome_words}"
                    + "".join(f"\n{x}, from the next run" for x in r.rules)
                    + (f"\n{r.note}" if r.note else "")
                    + ("" if r.committed else "\n(dry run; --commit to do it)")
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "checks":
            got = quality_checks_ops.quality_checks(conn)
            lines = [
                f"{c.name}, {c.group_words}: {c.words}  [{c.checked} of {c.points} points"
                + (f"; set by {c.set_by}" if c.set_by else "")
                + "]"
                + ("  OFF" if c.off else "")
                + (f"  NOT IN USE: {c.problem}" if c.problem else "")
                for c in got.checks
            ]
            _emit(args, got, "\n".join(lines) or "no custom checks")
            return 0
        if a == "custom":
            if args.remove:
                r = quality_checks_ops.remove_quality_check(
                    conn, args.name, by=_cli_actor(), commit=args.commit
                )
            elif not (args.group and (args.condition or args.learn)):
                print("give the group and the condition (or --learn), or --remove", file=sys.stderr)
                return 2
            else:
                r = quality_checks_ops.set_quality_check(
                    conn,
                    args.name,
                    args.group,
                    args.condition,
                    minutes=args.minutes,
                    unit=args.unit,
                    off=args.off,
                    by=_cli_actor(),
                    commit=args.commit,
                    time_zone=args.tz,
                    method=args.learn,
                    level=args.level,
                    least=args.least,
                )
            text = ""
            if r.ok and r.check:
                k = r.check
                text = (
                    (
                        f"{'' if r.committed else 'would remove: '}{k.name}: removed "
                        f"(it was {r.before})"
                        if args.remove
                        else f"{'' if r.committed else 'would set: '}{k.name}, "
                        f"{k.group_words}: {k.words}"
                        + (" (off)" if k.off else "")
                        + (f" (it was {r.before})" if r.before else "")
                        + f"\n{k.checked} of {k.points} points in the store would be checked"
                    )
                    + f"\n{r.note}"
                    + ("" if r.committed else "\n(dry run; --commit to do it)")
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "look":
            r = quality_checks_ops.look(
                conn,
                args.building,
                args.group,
                args.condition,
                args.start,
                args.end,
                minutes=args.minutes,
                unit=args.unit,
                time_zone=args.tz,
                method=args.learn,
                level=args.level,
                least=args.least,
            )
            lines = []
            if r.ok:
                lines.append(
                    f"{r.group_words}: {r.condition}\n{r.total} found"
                    + (f" ({len(r.found)} listed)" if r.truncated else "")
                    + f". {r.note}"
                )
                for x in r.found:
                    read = f"{x.low:g}" if x.low == x.high else f"{x.low:g} to {x.high:g}"
                    lines.append(
                        f"  {x.owner} {x.point}: {x.started_at:%Y-%m-%d %H:%M} to "
                        f"{x.ended_at:%Y-%m-%d %H:%M} UTC, {x.samples:,} "
                        f"sample{'' if x.samples == 1 else 's'}, read {read}"
                        + (f" {x.unit}" if x.unit else "")
                        + (
                            f" where {x.usual_low:g} to {x.usual_high:g} is usual"
                            if x.usual_low is not None and x.usual_high is not None
                            else ""
                        )
                    )
            _emit(args, r, "\n".join(lines), r.problems)
            return 0 if r.ok else 1
        if a == "critical":
            if args.group or args.on or args.point:
                r = quality_auto_ops.set_critical(
                    conn,
                    group=args.group,
                    on=args.on,
                    point=args.point,
                    critical=not args.not_critical,
                    remove=args.remove,
                    by=_cli_actor(),
                    commit=args.commit,
                )
                text = ""
                if r.ok and r.line:
                    did = "removed" if r.removed else "set"
                    text = (
                        f"{'' if r.committed else 'would be '}{did}: {r.line.words} "
                        f"[{r.line.points} points in the store]\n{r.note}"
                        + ("" if r.committed else "\n(dry run; --commit to do it)")
                    )
                _emit(args, r, text, r.problems)
                return 0 if r.ok else 1
            got = quality_auto_ops.critical(conn)
            lines = [
                f"{x.words}  [{x.points} points"
                + (f"; set by {x.set_by}" if x.set_by else "; comes with Plenum")
                + "]"
                + (f"  NOT IN USE: {x.problem}" if x.problem else "")
                for x in got.lines
            ] + [f"{got.points} critical points in the store"]
            _emit(args, got, "\n".join(lines))
            return 0
        if a == "auto":
            names = (
                "on", "missing", "spike", "range", "counter", "established_days",
                "long_days", "short_minutes", "long_minutes", "per_day",
            )  # fmt: skip
            given = {n: getattr(args, n) for n in names if getattr(args, n) is not None}
            if given:
                r = quality_auto_ops.set_auto(conn, **given, by=_cli_actor(), commit=args.commit)
            else:
                r = quality_auto_ops.auto(conn)
            text = ""
            if r.ok:
                x = r.auto
                kinds = ", ".join(KIND_WORDS[k].lower() for k in r.kinds) or "no kind of finding"
                text = (
                    f"automatic cleaning: {'ON' if x.on else 'off'}; cleans {kinds}\n"
                    f"a point is established after {x.established_days} days: findings up to "
                    f"{x.short_minutes} min are cleaned; after {x.long_days} days, up to "
                    f"{x.long_minutes} min; at most {x.per_day} a point a day\n"
                    f"cleaned by Plenum in the last 7 days: {r.cleaned_7d}"
                )
                if r.would is not None and r.cleaning:
                    text += "\n" + r.would.words
                if r.note:
                    text += f"\n{r.note}"
                if given and not r.committed:
                    text += "\n(dry run; --commit to do it)"
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "rules":
            got = quality_rules_ops.quality_rules(conn)
            lines = [
                f"rule, {KIND_WORDS[r.check]}, {r.group_words}: {r.words}  [{r.points} points"
                + (f"; set by {r.set_by}" if r.set_by else "")
                + "]"
                + (f"  NOT IN USE: {r.problem}" if r.problem else "")
                for r in got.rules
            ] + [
                f"default, {KIND_WORDS[d['check']]}, {d['group_words']}"
                + (f" in {d['unit']}" if d["unit"] else "")
                + f": {d['words']}"
                for d in got.defaults
            ]
            _emit(args, got, "\n".join(lines))
            return 0
        if a == "rule":
            if args.remove:
                r = quality_rules_ops.remove_quality_rule(
                    conn, args.check, args.group, unit=args.unit, commit=args.commit
                )
            else:
                r = quality_rules_ops.set_quality_rule(
                    conn,
                    args.check,
                    args.group,
                    off=args.off,
                    low=args.low,
                    high=args.high,
                    size=args.size,
                    hours=args.hours,
                    zero_ok=args.zero_ok,
                    intervals=args.intervals,
                    unit=args.unit,
                    by=_cli_actor(),
                    commit=args.commit,
                )
            text = ""
            if r.ok and r.rule:
                what = f"{KIND_WORDS[r.rule.check]}, {r.rule.group_words}"
                text = (
                    (
                        f"{'' if r.committed else 'would: '}{what}: rule removed "
                        f"(it was {r.before})"
                        if args.remove
                        else f"{'' if r.committed else 'would set: '}{what}: {r.rule.words}"
                        + (f" (it was {r.before})" if r.before else "")
                    )
                    + f"\n{r.rule.points} points in the store are in this group\n{r.note}"
                    + ("" if r.committed else "\n(dry run; --commit to do it)")
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        r = quality_ops.findings(
            conn,
            args.building,
            kind=args.kind,
            state=args.state,
            since=args.since,
            area=args.area,
            limit=args.limit,
            outcome=args.outcome,
        )
        lines = []
        if r.ok:
            lines.append(
                f"{r.target.name}: {r.total} findings, {r.now} going on now, "
                f"{r.undecided} to decide; checked through "
                f"{_when(r.checked_through)}"
                + (f"; last run failed: {r.last_error}" if r.last_error else "")
            )

            def when(x) -> str:
                return f"({_when(x.started_at)}" + (
                    f" to {_when(x.ended_at)})" if x.ended_at else ", still)"
                )

            def said(x) -> str:
                if not x.outcome:
                    return ""
                return f"  [{quality_ops.OUTCOME_WORDS.get(x.outcome, 'decided in part')}]"

            for o in r.outages:
                lines.append(f"Outage, {o.node}: {o.words}, {o.points} points  {when(o)}{said(o)}")
                if args.ids:
                    lines.append("      ids: " + " ".join(o.ids))
            for area, count in (("utility", r.utility), ("mechanical", r.mechanical)):
                if not count:
                    continue
                lines.append(f"{area.capitalize()}: {count} findings")
                for d in r.devices:
                    groups = [g for g in d.groups if g.area == area]
                    if not groups:
                        continue
                    h = d.health
                    lines.append(
                        f"  {d.label}  [{h.colour}"
                        + ("" if h.delivery is None else f", delivery {h.delivery}%")
                        + ("" if h.data is None else f", data {h.data}%")
                        + "]"
                    )
                    for g in groups:
                        who = (
                            f"{g.findings[0].owner} {g.findings[0].point}"
                            if g.points == 1
                            else f"{g.points} points"
                        )
                        lines.append(f"    {g.kind_words}, {who}: {g.words}  {when(g)}{said(g)}")
                        if args.ids:
                            lines.append("      ids: " + " ".join(f.id for f in g.findings))
            if r.truncated:
                lines.append(
                    f"{r.listed} of them are listed, those going on now first: narrow it with "
                    "--kind, --state, --area or --since, or raise --limit"
                )
        _emit(args, r, "\n".join(lines), r.problems)
        return 0 if r.ok else 1


def cmd_sampling(args: argparse.Namespace) -> int:
    """Sampling rules: which of a point's samples are kept in the store."""
    with connect(args.database_url) as conn:
        if args.action == "list":
            got = sampling_ops.sampling_rules(conn)
            lines = [
                ("default, " if r.default else "rule, ")
                + f"{r.group_words}: {r.words}"
                + (f" ({got.read_every})" if r.keep == "every" and got.read_every else "")
                + f"  [{r.points} of {got.points} points"
                + (f"; set by {r.set_by}" if r.set_by and r.set_by != "plenum" else "")
                + "]"
                + (f"  NOT IN USE: {r.problem}" if r.problem else "")
                for r in got.rules
            ]
            _emit(args, got, "\n".join(lines))
            return 0
        if args.action == "set":
            r = sampling_ops.set_sampling_rule(
                conn,
                args.group,
                every_minutes=args.every,
                on_change=args.on_change,
                heartbeat_minutes=args.heartbeat,
                by=_cli_actor(),
                commit=args.commit,
            )
        else:
            r = sampling_ops.remove_sampling_rule(
                conn, args.group, by=_cli_actor(), commit=args.commit
            )
        text = ""
        if r.ok and r.rule:
            where = "; ".join(f"{c.building} {c.points}" for c in r.buildings) or "none"
            what = (
                f"{r.rule.group_words}: {r.rule.words}"
                if args.action == "set"
                else f"{r.rule.group_words}: rule removed (it was {r.before})"
            )
            text = (
                f"{'' if r.committed else 'would set: ' if args.action == 'set' else 'would: '}"
                f"{what}\n{r.points_changed} points kept differently ({where})\n{r.note}"
                + ("" if r.committed else "\n(dry run; --commit to do it)")
            )
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def cmd_broker(args: argparse.Namespace) -> int:
    """Plenum's own MQTT broker (docs/data-integration.md, Plenum's broker)."""
    from plenum.ops import broker

    if args.action == "run":
        import logging

        from plenum import mqtt_broker

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        return mqtt_broker.run(args.database_url, every=args.every)
    layout = getattr(args, "layout", None)
    if layout and layout.lstrip().startswith("{"):
        try:
            layout = json.loads(layout)
        except ValueError:
            print("--layout is a preset's name or a JSON object", file=sys.stderr)
            return 1
    with connect(args.database_url) as conn:
        if args.action == "show":
            r = broker.broker(conn)
            where = f"port {r.port}" + (", encrypted (TLS)" if r.tls else ", not encrypted")
            lines = [
                f"Plenum's broker: {r.status}"
                + (f" ({r.error})" if r.error else "")
                + (f", Mosquitto {r.version}" if r.version and r.status == "running" else ""),
                f"  devices connect to this host on {where}; Plenum reads it on "
                f"{broker.LOCAL_HOST}:{r.local_port}",
                f"  listened to by the MQTT source {r.source}"
                if r.source
                else "  no MQTT source listens to it yet: plenum broker listen CODE",
            ]
            for x in r.logins:
                state = (
                    "off"
                    if not x.enabled
                    else f"connected from {x.address}"
                    if x.connected
                    else f"last seen {x.last_seen:%Y-%m-%d %H:%M} UTC"
                    if x.last_seen
                    else "not seen yet"
                )
                lines.append(f"  {x.name}: {state}; may publish to {', '.join(x.topics)}")
            _emit(args, r, "\n".join(lines))
            return 0
        if args.action == "listen":
            r = broker.add_broker_source(
                conn,
                args.code,
                args.label,
                args.topic or None,
                layout or "json",
                by=_cli_actor(),
                commit=args.commit,
            )
            text = (
                f"{'added' if r.committed else 'would add'} MQTT source {r.code}, which "
                "listens to Plenum's broker" + ("" if r.committed else "\n(dry run; --commit)")
            )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        made = None
        if args.action in ("on", "off", "set"):
            r = broker.set_broker(
                conn,
                {"on": True, "off": False}.get(args.action),
                getattr(args, "port", None),
                getattr(args, "local_port", None),
                getattr(args, "cert_file", None),
                getattr(args, "key_file", None),
                by=_cli_actor(),
                commit=args.commit,
            )
            what = {"on": "switched on", "off": "switched off", "set": "changed"}[args.action]
            text = f"Plenum's broker {what}" if r.committed else f"would be {what}"
        elif args.action == "add-login":
            r = made = broker.add_broker_login(
                conn, args.name, args.topic or None, args.note, by=_cli_actor(), commit=args.commit
            )
            text = (
                f"{'added' if r.committed else 'would add'} broker login {r.name}; "
                f"it may publish to {', '.join(r.topics)}"
            )
        elif args.action == "set-login":
            r = made = broker.set_broker_login(
                conn,
                args.name,
                args.topic or None,
                {"on": True, "off": False}.get(args.enabled),
                args.note,
                args.new_password,
                by=_cli_actor(),
                commit=args.commit,
            )
            text = f"{'changed' if r.committed else 'would change'} broker login {r.name}"
        else:
            r = broker.remove_broker_login(conn, args.name, by=_cli_actor(), commit=args.commit)
            text = f"{'removed' if r.committed else 'would remove'} broker login {r.name}"
        if made is not None and made.password and not args.json:
            text += (
                f"\npassword: {made.password}\n"
                "It is shown this once and is not kept: enter it in the device now."
            )
        if not r.committed and r.ok:
            text += "\n(dry run; --commit to do it)"
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def cmd_mqtt(args: argparse.Namespace) -> int:
    """MQTT sources: brokers Plenum listens to (docs/data-integration.md,
    MQTT sources)."""
    from plenum.ops import mqtt

    if args.action == "run":
        import logging

        from plenum import mqtt_listener

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        return mqtt_listener.run(args.database_url, every=args.every)
    if args.action == "presets":
        for name, p in mqtt.PRESETS.items():
            print(f"{name}: {p['label']}\n  {p['about']}\n  topics: {', '.join(p['topics'])}")
            print(f"  layout: {json.dumps(p['layout'])}")
        return 0
    with connect(args.database_url) as conn:
        if args.action == "list":
            r = mqtt.mqtt_sources(conn)
            lines = []
            for s in r.sources:
                where = f"{s.host}:{s.port}" + ("" if s.tls else " (not encrypted)")
                lines.append(
                    f"{s.code}  {s.label}: {s.status}"
                    + (f" ({s.last_error})" if s.last_error and s.status == "not connected" else "")
                )
                lines.append(
                    f"  broker {where}, login {s.credential or 'none'}, client name {s.client_id}"
                )
                lines.append(f"  topics: {', '.join(s.topics)}")
                heard = (
                    f"last message {s.last_message_at:%Y-%m-%d %H:%M} UTC"
                    if s.last_message_at
                    else "no message yet"
                )
                lines.append(
                    f"  {s.messages:,} messages ({s.unreadable:,} not readable), {heard}"
                    + (f"; last not readable: {s.last_unreadable}" if s.last_unreadable else "")
                )
                lines.append(
                    f"  {s.points:,} values in {s.groups:,} groups, {s.bound_points:,} bound; "
                    f"{s.samples:,} samples taken, {s.refused:,} not taken"
                    + (f" (last: {s.last_refusal})" if s.last_refusal else "")
                )
            _emit(args, r, "\n".join(lines) or "no MQTT sources")
            return 0
        if args.action == "check":
            from plenum import mqtt_listener

            cfg = next((c for c in mqtt.listen_config(conn) if c.code == args.code), None)
            if cfg is None:
                print(f"no MQTT source {args.code!r} that is switched on", file=sys.stderr)
                return 1
            print(
                f"connecting to {cfg.host}:{cfg.port} and listening for {args.seconds:g} s "
                f"to {', '.join(cfg.topics)} ..."
            )
            got = mqtt_listener.check(cfg, args.seconds)
            if args.json:
                print(json.dumps(got, indent=2, default=str))
                return 0 if got["connected"] else 1
            if not got["connected"]:
                print(f"not connected: {got['error']}", file=sys.stderr)
                return 1
            print(
                f"connected. {got['messages']:,} messages, {got['unreadable']:,} not readable"
                + (f" (last: {got['last_unreadable']})" if got["last_unreadable"] else "")
            )
            for device, d in list(got["devices"].items())[: args.show]:
                values = ", ".join(f"{k}={v}" for k, v in list(d["values"].items())[:12])
                print(f"  {device}: {values}  [time: {d['time']}]")
            if len(got["devices"]) > args.show:
                print(f"  ... and {len(got['devices']) - args.show:,} more devices")
            print("nothing was written")
            return 0
        layout = args.layout
        if layout and layout.lstrip().startswith("{"):
            try:
                layout = json.loads(layout)
            except ValueError:
                print("--layout is a preset's name or a JSON object", file=sys.stderr)
                return 1
        tls = None if args.tls is None else args.tls == "on"
        if args.action == "add":
            r = mqtt.add_mqtt_source(
                conn,
                args.code,
                args.host,
                args.label,
                args.port,
                True if tls is None else tls,
                args.topic or None,
                layout or "lorawan-uplink",
                args.credential,
                args.ca_file,
                args.client_id,
                by=_cli_actor(),
                commit=args.commit,
            )
            text = (
                f"{'added' if r.committed else 'would add'} MQTT source {r.code} ({r.label}), "
                f"connecting as {r.client_id}"
                + (
                    f"\nPlenum takes it up within seconds; try it with: plenum mqtt check {r.code}"
                    if r.committed
                    else "\n(dry run; --commit to add it)"
                )
            )
        else:
            switch = {"on": True, "off": False}
            r = mqtt.set_mqtt_source(
                conn,
                args.code,
                args.label,
                args.host,
                args.port,
                tls,
                args.topic or None,
                layout,
                args.credential,
                args.ca_file,
                args.client_id,
                switch.get(args.discover),
                switch.get(args.enabled),
                by=_cli_actor(),
                commit=args.commit,
            )
            text = f"{'changed' if r.committed else 'would change'} MQTT source {r.code}" + (
                "" if r.committed else "\n(dry run; --commit to change it)"
            )
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def cmd_haystack(args: argparse.Namespace) -> int:
    """Haystack sources: servers Plenum signs in to and reads stored history
    from (docs/data-integration.md, Haystack sources)."""
    from plenum.ops import haystack, sync

    if args.action == "run":
        import logging

        from plenum import haystack_reader

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        return haystack_reader.run(args.database_url, every=args.every)
    with connect(args.database_url) as conn:
        if args.action == "list":
            r = haystack.haystack_sources(conn)
            lines = []
            for s in r.sources:
                lines.append(
                    f"{s.code}  {s.label}: {s.status}"
                    + (f" ({s.last_error})" if s.last_error and s.status == "not connected" else "")
                )
                lines.append(
                    f"  {s.uri}"
                    + ("" if s.uri.startswith("https") else " (not encrypted)")
                    + f", login {s.credential or 'none'}"
                    + (f", signed in the {s.signed_in_as} way" if s.signed_in_as else "")
                    + (f"; {s.server}" if s.server else "")
                )
                learned = (
                    f"learned {s.learned_at:%Y-%m-%d %H:%M} UTC"
                    if s.learned_at
                    else "never learned"
                ) + (", a learn is asked for" if s.learn_asked_at else "")
                lines.append(
                    f"  lists '{s.learn_filter}' grouped by {s.group_tag}; {learned}"
                    + (f"; {s.learn_error}" if s.learn_error else "")
                )
                last = (
                    f"last round {s.cycle_at:%Y-%m-%d %H:%M} UTC: {s.cycle_points or 0:,} points "
                    f"in {s.cycle_s or 0:.0f} s, {s.behind:,} still behind"
                    if s.cycle_at
                    else "no round yet"
                )
                lines.append(
                    f"  every {s.every_s:,} s, {s.pause_ms:,} ms between requests; {last}; "
                    f"{s.requests:,} requests ({s.failed:,} not answered)"
                )
                lines.append(
                    f"  {s.points:,} points in {s.groups:,} groups, {s.bound_points:,} bound; "
                    f"{s.samples:,} samples taken, {s.refused:,} not taken"
                    + (f" (last: {s.last_refusal})" if s.last_refusal else "")
                )
            _emit(args, r, "\n".join(lines) or "no Haystack sources")
            return 0
        if args.action == "check":
            got = haystack.check(conn, args.code)
            lines = []
            if got.connected:
                what = ", ".join(f"{k} {v}" for k, v in sorted(got.server.items()))
                lines.append(f"signed in to {got.uri} the {got.signed_in_as} way")
                lines.append(f"  the server says: {what or 'nothing about itself'}")
                for p in got.points:
                    where = " / ".join(x for x in (p["group"], p["attributes"].get("equip")) if x)
                    lines.append(
                        f"  point {p['name']} ({p['kind']}, {p['unit'] or 'no unit'})"
                        + (f" in {where}" if where else "")
                    )
                if not got.points:
                    lines.append("  no record matches the source's filter")
                if got.history:
                    h = got.history
                    lines.append(
                        f"  history of {h['point']}, last day: {h['samples']:,} samples"
                        + (f", {h['first']} to {h['last']}" if h["samples"] else "")
                    )
                lines.append("nothing was written, here or on the server")
            _emit(args, got, "\n".join(lines), got.problems)
            return 0 if got.ok else 1
        if args.action == "learn":
            r = sync.ask_points(conn, args.code, by=_cli_actor(), commit=args.commit)
            text = (
                f"asked {r.code} for its point list: the reader takes it up within seconds"
                if r.committed
                else f"would ask {r.code} for its point list\n(dry run; --commit to ask)"
            )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if args.action == "add":
            r = haystack.add_haystack_source(
                conn,
                args.code,
                args.uri,
                args.label,
                args.credential,
                args.sign_in or "auto",
                args.ca_file,
                args.filter,
                args.group_tag,
                args.every,
                args.pause,
                by=_cli_actor(),
                commit=args.commit,
            )
            text = (
                f"{'added' if r.committed else 'would add'} Haystack source {r.code} ({r.label})"
                + (
                    f"\ntry it with: plenum haystack check {r.code}\n"
                    f"then list its points with: plenum haystack learn {r.code} --commit"
                    if r.committed
                    else "\n(dry run; --commit to add it)"
                )
            )
        else:
            r = haystack.set_haystack_source(
                conn,
                args.code,
                args.label,
                args.uri,
                args.credential,
                args.sign_in,
                args.ca_file,
                args.filter,
                args.group_tag,
                args.every,
                args.pause,
                {"on": True, "off": False}.get(args.enabled),
                by=_cli_actor(),
                commit=args.commit,
            )
            text = f"{'changed' if r.committed else 'would change'} Haystack source {r.code}" + (
                "" if r.committed else "\n(dry run; --commit to change it)"
            )
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def cmd_sync(args: argparse.Namespace) -> int:
    """Sync sources: systems that send Plenum their points and samples, with
    their own times (docs/data-integration.md, Sync sources)."""
    from plenum.ops import sync

    with connect(args.database_url) as conn:
        if args.action == "list":
            r = sync.sync_sources(conn)
            lines = []
            for s in r.sources:
                heard = f"last heard {s.seen_at:%Y-%m-%d %H:%M} UTC" if s.seen_at else "never heard"
                lines.append(
                    f"{s.code}  {s.label}: {s.status}, {heard}"
                    + (f" ({s.sender})" if s.sender else "")
                )
                learned = (
                    f"learned {s.points_at:%Y-%m-%d %H:%M} UTC" if s.points_at else "never learned"
                ) + (", a learn is asked and waiting for the sender" if s.points_asked_at else "")
                lines.append(f"  project: {s.scope or 'any'}; {learned}")
                lines.append(
                    f"  {s.points:,} points in {s.groups:,} sites, {s.bound_points:,} bound; "
                    f"{s.samples:,} samples taken, {s.refused:,} not taken"
                    + (f" (last: {s.last_refusal})" if s.last_refusal else "")
                )
            _emit(args, r, "\n".join(lines) or "no sync sources")
            return 0
        if args.action == "points":
            try:
                if args.bound:
                    r = sync.sync_points(conn, args.code)
                    lines = [
                        f"{p.site} / {p.equip or '(no equipment)'} / {p.source_name}"
                        f"  ->  {p.name}"
                        + (f" on {p.on}" if p.on else "")
                        + (
                            f"  through {p.received_through:%Y-%m-%d %H:%M} UTC"
                            if p.received_through
                            else "  nothing received"
                        )
                        for p in r.points
                    ]
                    _emit(args, r, "\n".join(lines) or "no bound points")
                    return 0
                site = None
                if args.site:
                    sites = sync.sync_tree(conn, args.code).sites
                    site = next((x["id"] for x in sites if args.site in (x["name"], x["id"])), None)
                    if site is None:
                        raise LookupError(f"{args.code} has no site {args.site!r}")
                r = sync.sync_tree(
                    conn, args.code, site, args.equip, args.find, unbound=args.unbound
                )
            except LookupError as exc:
                print(exc, file=sys.stderr)
                return 1
            if r.level == "sites":
                lines = [
                    f"{x['name']}: {x['points']:,} points on {x['equips']:,} equipment, "
                    f"{x['bound']:,} bound" + ("" if x["enabled"] else " (switched off)")
                    for x in r.sites
                ]
            elif r.level == "equips":
                lines = [
                    f"{' / '.join([*x['path'], x['name'] or '(no equipment)'])}: "
                    f"{x['points']:,} points, {x['bound']:,} bound"
                    for x in r.equips
                ]
            else:
                lines = [
                    f"{'bound  ' if p.bound_to else 'unbound'}  {p.name}"
                    + (f" [{p.unit}]" if p.unit else "")
                    + f"  {p.external_id}"
                    for p in r.points
                ]
                if r.truncated:
                    lines.append("... more: narrow with --find")
            _emit(args, r, "\n".join(lines) or "nothing")
            return 0
        if args.action == "past":
            return _sync_past(conn, args)
        if args.action in ("set", "learn"):
            if args.action == "set":
                r = sync.set_sync_source(
                    conn, args.code, args.project, by=_cli_actor(), commit=args.commit
                )
                done = (
                    f"sync source {r.code} is for the project {r.scope!r}: a sender in any "
                    "other is refused"
                    if r.scope
                    else f"sync source {r.code} takes a sender in any project"
                )
            else:
                r = sync.ask_points(conn, args.code, by=_cli_actor(), commit=args.commit)
                done = (
                    f"asked {r.code} for its point list: its sender sends it at its next call "
                    "(plenum sync list shows when it has)"
                )
            text = "" if not r.ok else done if r.committed else f"[dry run (add --commit)] {done}"
            _emit(args, r, text, r.problems)
            for p in r.problems:
                print(f"  {p}", file=sys.stderr)
            return 0 if r.ok else 1
        if args.action == "add":
            r = sync.add_sync_source(
                conn, args.code, args.label, by=_cli_actor(), commit=args.commit
            )
        else:
            r = sync.renew_sync_token(conn, args.code, by=_cli_actor(), commit=args.commit)
        if not r.ok:
            text = ""
        elif not r.committed:
            what = "would add" if args.action == "add" else "would renew the token of"
            text = f"{what} sync source {r.code} [dry run (add --commit)]"
        else:
            text = (
                f"sync source {r.code}: token (shown once, Plenum keeps only its hash)\n"
                f"  {r.token}\n"
                "Give it and Plenum's address to the sender."
                + (f" {r.revoked} earlier token stopped working." if r.revoked else "")
            )
        _emit(args, r, text, r.problems)
        for p in r.problems:
            print(f"  {p}", file=sys.stderr)
        return 0 if r.ok else 1


def _sync_past(conn, args: argparse.Namespace) -> int:
    """`plenum sync past`: a source's past data (ops/past.py)."""
    from plenum.ops import past

    dry = "" if args.commit else " [dry run (add --commit)]"
    if args.work:
        n = past.work(conn)
        print(f"{n} {'month' if n == 1 else 'months'} copied to the points")
        return 0
    if args.cancel or args.retry:
        r = (
            past.cancel_past(conn, args.cancel, by=_cli_actor(), commit=args.commit)
            if args.cancel
            else past.retry_past(conn, args.retry, by=_cli_actor(), commit=args.commit)
        )
        what = "cancelled" if args.cancel else "taken up again"
        text = f"past data for {r.site}: {what}{dry}" + (f". {r.note}" if r.note else "")
        _emit(args, r, text if r.ok else "", r.problems)
        for p in r.problems:
            print(f"  {p}", file=sys.stderr)
        return 0 if r.ok else 1
    if args.ask:
        r = past.ask_past(
            conn, args.code, args.site, args.since, args.again, by=_cli_actor(), commit=args.commit
        )
        lines = []
        if r.ok:
            lines.append(
                f"{r.source}: past data from {r.since} to {r.until} for {r.points:,} points "
                f"at {len(r.sites)} {'site' if len(r.sites) == 1 else 'sites'}{dry}"
            )
            lines += [
                f"  {x['site']}: {x['points']:,} points, {x['months']} months" for x in r.sites
            ]
            if r.note:
                lines.append("  " + r.note)
        _emit(args, r, "\n".join(lines), r.problems)
        for p in r.problems:
            print(f"  {p}", file=sys.stderr)
        return 0 if r.ok else 1
    r = past.past_data(conn, args.code)
    lines = []
    for x in r.sites:
        if x.ready or args.all:
            lines.append(
                f"{x.name}: {x.ready:,} points take past data ({x.bound:,} bound of "
                f"{x.points:,} listed)"
                + (f", sent back to {x.sent_from}" if x.sent_from else "")
                + (", being brought in" if x.asked else "")
            )
    if r.ok and not lines:
        lines.append("no point takes past data from this source yet")
    for q in r.requests:
        lines.append(
            f"{q.site}  {q.since} to {q.until}: {q.state}, {q.months_done} of {q.months_all} "
            f"months in, {q.sent_rows:,} rows sent, {q.samples:,} samples added  [{q.id}]"
            + (f"\n  {q.error}" if q.error else "")
        )
        if args.months:
            lines += [
                f"  {m.month}  {m.state:<8}"
                + (f" {m.sent_rows:>12,} rows" if m.sent_rows is not None else "")
                + (f" {m.samples:>12,} added" if m.samples is not None else "")
                + (f"  ({m.error or m.note})" if m.error or m.note else "")
                for m in q.months
            ]
    _emit(args, r, "\n".join(lines), r.problems)
    for p in r.problems:
        print(f"  {p}", file=sys.stderr)
    return 0 if r.ok else 1


def cmd_history(args: argparse.Namespace) -> int:
    """History import: past samples from a landing table in the store into
    point data (docs/publish.md, History import)."""
    with connect(args.database_url) as conn:
        a = args.action
        verb = lambda r: "committed" if r.committed else "dry run (add --commit)"  # noqa: E731
        if a == "status":
            r = ops.history_status(conn, args.building)
            lines = []
            if r.target:
                lines.append(
                    f"{r.target.name}: {r.with_id:,} of {r.points:,} published points carry a "
                    f"historian id; {r.landed:,} rows wait in the landing table for "
                    f"{r.sources:,} of them"
                )
                if r.why_not:
                    lines.append(f"  {r.why_not}")
                for m in r.months:
                    was = (
                        f", {m.copied:,} samples copied {m.copied_at:%Y-%m-%d} "
                        f"by {m.copied_by or '?'}"
                        if m.copied_at
                        else ""
                    )
                    gone = ", landing rows cleared" if m.cleared_at else ""
                    err = f"  ({m.error})" if m.error and m.state == "failed" else ""
                    lines.append(f"  {m.month}  {m.state:<8} {m.landed:>12,} rows{was}{gone}{err}")
                for x in r.left_out:
                    lines.append(f"  left out: {x.point}: {x.why}")
                if r.no_history_count:
                    lines.append(
                        f"  {r.no_history_count:,} points with a historian id have nothing in "
                        f"the landing table: {', '.join(r.no_history[:10])}"
                        + (", …" if r.no_history_count > 10 else "")
                    )
            else:
                for b in r.buildings:
                    lines.append(
                        f"{b.name}: {b.with_id:,} of {b.points:,} published points carry a "
                        "historian id"
                    )
                if not r.buildings and r.ok:
                    lines.append("no building's point data has been started")
            if r.unclaimed_count:
                lines.append(
                    f"{r.unclaimed_count:,} source ids in the landing table "
                    f"({r.unclaimed_samples:,} rows) are claimed by no published point:"
                )
                lines += [
                    f"  {u.source_id}  {u.samples:,} rows  {u.first:%Y-%m-%d} to {u.last:%Y-%m-%d}"
                    for u in r.unclaimed[:20]
                ]
            _emit(args, r, "\n".join(lines), r.problems)
            return 0 if r.ok else 1
        if a == "template":
            t = ops.history_file_template()
            if args.json:
                print(json.dumps(t, indent=2))
            else:
                print(t["example_csv"], end="")
            return 0
        if a == "load":
            r = ops.load_history(conn, args.file, by=_cli_actor(), commit=args.commit)
            span = f", {r.first:%Y-%m-%d} to {r.last:%Y-%m-%d}" if r.first and r.last else ""
            text = (
                f"{r.file}: {r.samples:,} samples of {r.sources:,} source ids{span}"
                + (f", {r.skipped:,} rows skipped (no id, time or value)" if r.skipped else "")
                + f" [{verb(r)}]"
            )
            _emit(args, r, text if r.ok else "", r.problems)
            return 0 if r.ok else 1
        if a == "copy":
            r = ops.copy_history(
                conn,
                args.building,
                month=args.month,
                again=args.again,
                by=_cli_actor(),
                commit=args.commit,
            )
            lines = []
            if r.target and r.months:
                lines.append(
                    f"{r.target.name}: {len(r.months)} "
                    f"{'month' if len(r.months) == 1 else 'months'}, {r.landed:,} landing rows, "
                    f"for {r.points:,} points [{verb(r)}]"
                )
                lines += [
                    f"  {m.month}  {m.state:<8} {m.landed:>12,} rows"
                    + (f"  would add {m.would_add:,}" if m.would_add is not None else "")
                    + (f"  ({m.error})" if m.state == "failed" and m.error else "")
                    for m in r.months
                ]
                lines += [f"  left out: {x.point}: {x.why}" for x in r.left_out]
                if r.no_history_count:
                    lines.append(
                        f"  {r.no_history_count:,} points with a historian id have nothing in "
                        "the landing table (plenum history status names them)"
                    )
                if r.note:
                    lines.append("  " + r.note)
            _emit(args, r, "\n".join(lines), r.problems)
            return 0 if r.ok else 1
        if a == "clear":
            r = ops.clear_history(conn, args.building, by=_cli_actor(), commit=args.commit)
            text = f"{r.target.name}: {r.samples:,} landing rows [{verb(r)}]" if r.target else ""
            if r.note:
                text += "\n  " + r.note
            _emit(args, r, text if r.ok else "", r.problems)
            return 0 if r.ok else 1
        if a == "start":
            since = None
            if args.since and args.since != "first":
                since = dt.datetime.fromisoformat(args.since)
            r = ops.set_history_start(conn, args.point, since, by=_cli_actor(), commit=args.commit)
            when = f"{r.since:%Y-%m-%d %H:%M} UTC" if r.since else "its first sample"
            _emit(args, r, f"{r.point}: history is taken from {when} [{verb(r)}]", r.problems)
            return 0 if r.ok else 1
        r = ops.remove_history(conn, args.point, by=_cli_actor(), commit=args.commit)
        text = f"{r.point}: {r.samples:,} imported samples [{verb(r)}]"
        if r.note:
            text += "\n  " + r.note
        _emit(args, r, text if r.ok else "", r.problems)
        return 0 if r.ok else 1


def cmd_publish(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        a = args.action
        if a == "status":
            r = publish_ops.publish_status(conn)
            s = r.store
            lines = [
                f"store: {s.username}@{s.host}:{s.port}/{s.database}"
                if s.configured
                else "store: not set up (plenum publish store ...)",
                f"building records: {_publish_state(r.building_list)}  ({r.building_count} "
                f"buildings, {r.records_changed} not published as they are now)",
            ]
            for b in r.buildings:
                areas = (b.spatial, b.mechanical, b.utilities, b.wiki, b.points)
                if all(a.status == "never" for a in areas) and not args.all:
                    continue
                lines.append(f"  {b.name} ({b.code or '-'})")
                lines.append(f"    spatial:    {_publish_state(b.spatial)}")
                lines.append(f"    mechanical: {_publish_state(b.mechanical)}")
                lines.append(f"    utilities:  {_publish_state(b.utilities)}")
                lines.append(f"    wiki:       {_publish_state(b.wiki)}")
                lines.append(f"    point data: {_points_state(b.points)}")
            for kind, names in r.unplaced.items():
                lines.append(
                    f"in no building, so never published: {len(names)} {kind} "
                    f"({', '.join(names[:8])}{', ...' if len(names) > 8 else ''})"
                )
            for line in r.added:
                lines.append(f"total adds several meters (double if they measure the same): {line}")
            _emit(args, r, "\n".join(lines))
            return 0
        if a == "store":
            password = getpass.getpass(
                "The store account's password (empty keeps the one stored): "
            )
            r = publish_ops.set_store_settings(
                conn,
                args.host,
                args.username,
                port=args.port,
                database=args.database,
                secure=args.secure,
                password=password or None,
                actor=_cli_actor(),
            )
            _emit(args, r, f"saved: {r.username}@{r.host}:{r.port}/{r.database}", r.problems)
            return 0 if r.ok else 1
        if a == "test":
            c = publish_ops.test_store(conn, actor=_cli_actor())
            print(
                f"OK: ClickHouse {c.version}, database {c.database}"
                if c.ok
                else "NOT USABLE:\n  " + "\n  ".join(c.problems)
            )
            return 0 if c.ok else 1
        if a == "stream":
            began = time.monotonic()
            t = stream_ops.stream(conn, budget_s=args.seconds)
            lines = [
                f"{b.name}: "
                + (
                    f"NOT SENT: {b.error}"
                    if b.error
                    else f"{b.rows} samples of {b.flowing} points"
                    + (f", {b.waiting} points waiting for a person" if b.waiting else "")
                    + (
                        f", samples came late for {b.late} virtual point"
                        f"{'' if b.late == 1 else 's'}, worked out again there"
                        if b.late
                        else ""
                    )
                    + ("" if b.caught_up else "; more to send, the next run goes on")
                )
                for b in t.buildings
            ]
            text = (
                "another run is at work"
                if t.busy
                else "\n".join(lines) or "no building's point data is streaming"
            )
            _emit(args, t, text, t.problems)
            v, v_failed = None, False
            # one building's send failing is that building's: the others' samples
            # went, and are worked out and checked (0.45.2). Nothing goes on when
            # nothing could be sent (the store could not be opened) or another
            # run is at work
            sent = not t.busy and not t.problems
            if sent:
                # the virtual points are worked out from what was just sent (0.21.0).
                # Their failing does not keep the checks below from running (0.45.1):
                # the run's error is recorded on Diagnostics by the job itself
                try:
                    v = virtual_calc_ops.run(
                        conn, budget_s=_left(args, began, args.quality_seconds, keep=_AFTER_FLOOR)
                    )
                except Exception as exc:  # noqa: BLE001
                    conn.rollback()
                    v_failed = True
                    print(f"  virtual points NOT WORKED OUT: {exc}", file=sys.stderr)
            if v is not None:
                for p in v.points:
                    if args.json or not (p.samples or p.error):
                        continue
                    did = f"NOT WORKED OUT: {p.error}" if p.error else f"{p.samples:,} samples"
                    more = "" if p.caught_up or p.error else "; more to do, the next run goes on"
                    print(f"  virtual point {p.name}: {did}{more}")
                for line in v.problems:
                    print("  " + line, file=sys.stderr)
            if sent and not args.no_quality:
                # the samples just sent go through the checks (0.20.0)
                # within what is left of the run's time, so that a slow check
                # never holds back the next send (0.45.3)
                q = quality_ops.run(conn, budget_s=_left(args, began, args.quality_seconds))
                if not args.json:
                    print(_quality_lines(q))
                for line in q.problems:
                    print("  " + line, file=sys.stderr)
                return 0 if t.ok and q.ok and not v_failed else 1
            return 0 if t.ok and not v_failed else 1
        if a == "stop":
            w = stream_ops.stop_streaming(conn, args.building, by=_cli_actor(), commit=args.commit)
            text = (
                f"{w.target.name}'s point data is stopped; what is in the store stays"
                if w.committed
                else f"would stop {w.target.name}'s point data\n(dry run; --commit to stop it)"
                if w.target and w.ok
                else ""
            )
            _emit(args, w, text, w.problems)
            return 0 if w.ok else 1
        if a == "start" and (args.all or not args.building):
            if not args.all or args.building:
                raise SystemExit("give a building, or --all")
            s = stream_ops.start_streaming_all(conn, by=_cli_actor(), commit=args.commit)
            lines = [
                f"  {x['building']}: {x['points']} points" + (" (again)" if x["again"] else "")
                for x in s.buildings
            ]
            lines += [f"  left out: {x['building']}: {x['why']}" for x in s.skipped]
            head = (
                f"started {len(s.started)} buildings' point data"
                if s.committed
                else f"would start {len(s.buildings)} buildings' point data"
                + ("" if not s.buildings else " (dry run; --commit to start them)")
            )
            if s.committed and not args.json:
                print("\n".join([head, *lines]))  # some started: say which, then what failed
                for line in s.problems:
                    print("  " + line, file=sys.stderr)
            else:
                _emit(args, s, "\n".join([head, *lines]), s.problems)
            return 0 if s.ok else 1
        if a == "start":
            r = stream_ops.start_streaming(conn, args.building, by=_cli_actor(), commit=args.commit)
            n = r.rows.get("point", 0)
            text = (
                f"{r.target.name}'s point data is streaming: {n} points published as "
                f"publish {r.publish_no}; the samples already stored are sent first"
                if r.committed
                else f"would start {r.target.name}'s point data: {n} points"
                "\n(dry run; --commit to start it)"
                if r.target and r.ok
                else ""
            )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if a == "changed":
            c = publish_ops.publish_changed(
                conn, by=_cli_actor(), commit=args.commit, first=args.first
            )
            names = (
                "\n  ".join(
                    f"{x['building']}, {x['area']}" + (" (first time)" if x["first"] else "")
                    for x in c.areas
                )
                or "nothing"
            )
            if c.problems:
                text = "\n".join(c.problems)
            elif c.committed:
                text = f"published:\n  {names}"
            else:
                text = f"to publish:\n  {names}" + (
                    "\n(dry run; --commit to publish them)" if c.areas else ""
                )
            _emit(args, c, text)
            return 0 if c.ok else 1
        r = publish_ops.publish(
            conn,
            a,
            getattr(args, "building", None),
            by=_cli_actor(),
            commit=args.commit,
        )
        what = f"{r.target.name}, {r.area}" if r.target else "every building's record"
        if r.record:
            what += " (with the building's own record)"
        counts = ", ".join(f"{n} {t}" for t, n in r.rows.items())
        if r.withdrawn:
            text = (
                f"{r.target.name}'s wiki page was taken down: "
                + (
                    "it is out of the store"
                    if r.committed
                    else "publishing takes it out of the store"
                )
                + ("" if r.committed else "\n(dry run; --commit to publish)")
            )
        elif r.committed:
            text = f"published {what} as publish {r.publish_no}: {counts}"
        else:
            text = (
                f"would publish {what}: {counts}"
                + ("" if r.changed else "  (nothing changed since the last publish)")
                + "\n(dry run; --commit to publish)"
            )
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def _points_state(s) -> str:
    if s.status == "never":
        return s.blocked or ("off" if s.count else "no points bound")
    if s.streaming:
        newest = (
            f"newest sample sent {s.newest_sent:%Y-%m-%d %H:%M} UTC"
            if s.newest_sent
            else "nothing sent yet"
        )
        text = f"streaming, {s.flowing} of {s.count} points, {newest}"
    else:
        text = "stopped"
    if s.status == "changed":
        text += f"; CHANGED since publish {s.publish_no}"
        if s.waiting:
            text += f" ({s.waiting} waiting for a person)"
    if s.last_error:
        text += f"; last run failed: {s.last_error}"
    return text


def _publish_state(s) -> str:
    if s.blocked:
        return s.blocked
    if s.status == "never":
        return "never published"
    when = s.published_at.strftime("%Y-%m-%d %H:%M") if s.published_at else "?"
    what = "up to date" if s.status == "current" else "CHANGED since"
    return f"{what} (publish {s.publish_no}, {when}, by {s.published_by or '?'})"


def cmd_completeness(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.completeness(conn, site=args.site, stage=args.stage, blocking_only=args.blocking)
    if args.site and not r.site_ids:
        _emit(args, r, f"no site named {args.site!r}")
        return 1
    lines = []
    for c in r.checks:
        lines.append(
            f"{c.severity:<9} {c.code:<26} {c.count.have:>6} of {c.count.population:<6} "
            f"gap {c.gap:<6} {c.description}"
        )
        if c.gap:
            lines.append(f"          closes by: {c.closes_by}")
            for s in c.samples:
                lines.append(f"          - {s.external_id or s.id}  {s.name}  ({s.curie})")
    lines.append("passes" if r.passes else f"blocked by {len(r.blocking)} check(s)")
    _emit(args, r, "\n".join(lines))
    return 0 if r.passes else 1


def _render_node(n: ops.core.Node, indent: int, out: list[str]) -> None:
    ids = " ".join(f"{k}:{v}" for k, v in n.identifiers.items())
    st = f" [{n.space_type}]" if n.space_type else ""
    out.append(f"{'  ' * indent}{n.name}  ({n.curie}){st}  {ids}")
    for a in n.attributes:
        unit = f" {a.unit}" if a.unit else ""
        out.append(
            f"{'  ' * indent}  · {a.key} = {a.value}{unit}  <{a.source_system} {a.confidence:.2f}>"
        )
    for c in n.children:
        _render_node(c, indent + 1, out)
    hidden = n.child_count - len(n.children)
    if hidden > 0:
        out.append(f"{'  ' * (indent + 1)}… {hidden} more (raise --depth)")


def cmd_tree(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.tree(conn, root=args.root, depth=args.depth, attributes=not args.no_attributes)
    if args.root is not None and not r.roots:
        _emit(args, r, "", [r.refusal(args.root)])
        return 1
    out: list[str] = []
    for n in r.roots:
        _render_node(n, 0, out)
    _emit(args, r, "\n".join(out) if out else "(no locations)")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.inspect_source(args.file, conn)
    lines = [
        f"{r.file}: {r.rows} rows, header at row {r.skip_rows + 1}, "
        f"delimiter {r.delimiter!r}, {r.encoding}"
    ]
    for c in r.columns:
        flag = " unique" if c.unique else ""
        lines.append(
            f"  {c.name:<28} {c.type:<7} {c.non_empty:>6} filled {c.distinct:>6} distinct{flag}"
            f"   e.g. {', '.join(c.samples[:3])}"
        )
    for p in r.presets:
        lines.append(f"  preset fits: {p.name} ({p.source}, {p.columns_used} columns)")
    _emit(args, r, "\n".join(lines))
    return 0


def _groups_text(groups) -> list[str]:
    lines = []
    for g in groups:
        subj = ", ".join(
            str(x.get("value", x.get("column", x.get("preset", x)))) for x in g.subjects
        )
        more = f" (+{g.count - len(g.subjects)} more)" if g.count > len(g.subjects) else ""
        lines.append(
            f"  {g.group_key:<36} {g.kind:<14} {g.method:<22} {g.count:>4} × "
            f"{json.dumps(g.proposed)}  {g.confidence:.2f}\n      {subj}{more}"
        )
    return lines


def cmd_propose_mapping(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.propose_mapping(conn, args.file, args.scope, args.source)
    lines = [
        f"{r.columns.have} of {r.columns.population} columns classified; "
        f"{r.values.have} of {r.values.population} room-type values classified"
    ]
    lines += _groups_text(r.groups)
    for c in r.unclassified_columns:
        lines.append(f"  unclassified column: {c.name}  ({c.type}, {c.distinct} distinct)")
    for v in r.unclassified_values:
        lines.append(f"  unclassified value: {v['value']!r} in {v['column']} ({v['rows']} rows)")
    _emit(args, r, "\n".join(lines))
    return 0


def cmd_proposals(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.proposals(conn, args.scope, args.status, args.kind)
    lines = [f"{r.total} {r.status} proposal(s) in {r.scope!r}, {len(r.groups)} group(s)"]
    lines += _groups_text(r.groups)
    _emit(args, r, "\n".join(lines))
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    value = json.loads(args.value) if args.value else None
    with connect(args.database_url) as conn:
        r = ops.decide(
            conn, args.decision, args.group, args.ids, value, args.scope, args.by, args.note
        )
    _emit(args, r, f"{r.decision}: {r.decided} proposal(s); {r.aliases_learned} alias(es) learned")
    return 0 if r.decided else 1


def cmd_edit(args: argparse.Namespace) -> int:
    kw = {"by": args.by or "cli", "note": args.note, "commit": args.commit}
    with connect(args.database_url) as conn:
        if args.action == "rename":
            r = ops.rename(conn, args.target, args.name, **kw)
        elif args.action == "move":
            r = ops.move(conn, args.target, None if args.root else args.parent, **kw)
        elif args.action == "create":
            r = ops.create(conn, args.name, args.brick_class, args.parent, args.space_type, **kw)
        elif args.action == "remove":
            r = ops.remove(conn, args.target, **kw)
        elif args.action == "link":
            r = ops.link(conn, args.target, args.source, args.external_id, **kw)
        elif args.action == "unlink":
            r = ops.unlink(conn, args.target, args.source, **kw)
        elif args.action == "set":
            r = ops.set_attribute(conn, args.target, args.key, args.value, args.unit, **kw)
        elif args.action == "clear":
            r = ops.clear_attribute(conn, args.target, args.key, **kw)
        elif args.action == "define":
            r = ops.define_attribute(
                conn, args.key, args.label, args.applies_to, args.datatype, args.unit, None, **kw
            )
        elif args.action == "undefine":
            r = ops.remove_attribute_def(conn, args.key, **kw)
        elif args.action == "facts":
            f = ops.site_facts(conn)
            lines = [
                f"{x.key:<28} {x.label} [{x.datatype}{', ' + x.unit if x.unit else ''}] "
                f"on {', '.join(c['label'] for c in x.applies_to)}; {x.values} value(s)"
                for x in f.facts
            ]
            _emit(args, f, "\n".join(lines) or "this site has defined no facts of its own")
            return 0
        elif args.action == "create-equipment":
            r = ops.create_equipment(
                conn, args.name, args.brick_class, args.location, args.connection, **kw
            )
        elif args.action == "bind":
            r = ops.bind(conn, args.point, args.target, args.name, args.brick_class, **kw)
        elif args.action == "bind-connection":
            r = ops.bind_connection(conn, args.connection, args.target, args.brick_class, **kw)
        elif args.action == "unbind":
            r = ops.unbind(conn, args.point, **kw)
        elif args.action == "move-point":
            if bool(args.to) == bool(args.part):
                print("give --to or --part, one of them", file=sys.stderr)
                return 2
            move = {"point": args.point}
            if args.to:
                move["to"] = args.to
            else:
                move["new_part"] = {"name": args.part, "brick_class": args.part_class}
            m = ops.move_points(conn, [move], **kw)
            verb = "committed" if m.committed else "dry run (add --commit)"
            lines = [f"{x['point']}: {x['from']} -> {x['to']}" for x in m.moved]
            made = [f"new part {x['name']} ({x['class']}) of {x['part_of']}" for x in m.parts_made]
            _emit(args, m, "; ".join(made + lines) + f" [{verb}]", m.problems)
            return 0 if m.ok else 1
        else:
            r = ops.restore(conn, args.target, **kw)
    who = (
        f"{r.target.name} ({r.target.curie})"
        if r.target
        else getattr(args, "name", args.key if hasattr(args, "key") else "")
    )
    verb = "committed" if r.committed else "dry run (add --commit)"
    if isinstance(r, ops.BindResult):
        pts = ", ".join(p.name for p in r.points[:8]) + (" …" if len(r.points) > 8 else "")
        _emit(args, r, f"{r.action} {who}: {len(r.points)} point(s) {pts} [{verb}]", r.problems)
        return 0 if r.ok else 1
    extra = f"; {r.descendants} descendant(s) with it" if r.descendants else ""
    _emit(args, r, f"{r.action} {who}: {r.before} -> {r.after}{extra} [{verb}]", r.problems)
    return 0 if r.ok else 1


def cmd_trend(args: argparse.Namespace) -> int:
    """Points over time, read from the data foundation (what Trends shows)."""
    import datetime as dt

    end = args.end or dt.datetime.now(dt.UTC).replace(tzinfo=None).isoformat()
    start = (
        args.start
        or (
            dt.datetime.fromisoformat(end.replace("Z", "+00:00")) - dt.timedelta(hours=24)
        ).isoformat()
    )
    with connect(args.database_url) as conn:
        r = ops.trend(conn, args.points, start, end, args.interval, args.time_zone)
    lines = []
    for p in r.points:
        unit = f" {p.unit}" if p.unit else ""
        lines.append(f"{p.owner}: {p.name} ({p.samples} samples){unit}")
        if p.problem:
            lines.append("  " + p.problem)
        for t, v, _lo, _hi, mark in p.values:
            lines.append(f"  {t}  {'' if v is None else v}{'  ' + mark if mark else ''}")
    _emit(args, r, "\n".join(lines), r.problems)
    return 0 if r.ok else 1


def cmd_store_tables(args: argparse.Namespace) -> int:
    """The data foundation's tables, as Ask reads them (0.46.0)."""
    from plenum.ops import ask as ask_ops

    with connect(args.database_url) as conn:
        r = ask_ops.store_tables(conn, args.tables or None)
    lines = []
    for t in r.tables:
        rows = "" if t.rows is None else f"  ({t.rows:,} rows)"
        lines.append(f"{t.name}{rows}: {t.description}")
        for c in t.columns:
            lines.append(f"  {c.name} {c.type}" + (f": {c.description}" if c.description else ""))
    _emit(args, r, "\n".join(lines + r.notes), r.problems)
    return 0 if r.ok else 1


def cmd_store_query(args: argparse.Namespace) -> int:
    """One read-only query on the data foundation, with Ask's guard and
    limits (0.46.0, docs/ask.md)."""
    from plenum.ops import ask as ask_ops

    with connect(args.database_url) as conn:
        r = ask_ops.run_query(conn, args.sql)
    lines = ["\t".join(r.columns)] if r.columns else []
    lines += ["\t".join("" if v is None else str(v) for v in row) for row in r.rows]
    if r.ok:
        more = ", more were left out" if r.truncated else ""
        lines.append(f"({r.row_count:,} rows{more}; {r.elapsed_ms:,} ms)")
    _emit(args, r, "\n".join(lines), r.problems)
    return 0 if r.ok else 1


MISSING_CHOICES = ("carry", "gap")
MISSING_HELP = (
    "when an input has no reading for a step: carry (use its last reading; levels such as "
    "temperature or power) or gap (leave the step empty; usage such as energy, water, gas)"
)


def cmd_virtual(args: argparse.Namespace) -> int:
    """Virtual points: points worked out from other points by a formula."""
    with connect(args.database_url) as conn:
        a = args.action
        if a == "list":
            r = ops.virtual_points(conn, args.building)
            lines = [
                f"{p.owner}: {p.name} = {p.formula}  [{p.unit or 'no unit'}; every "
                f"{p.step_s} s; {'no reading: gap' if p.missing == 'gap' else 'carries'}; "
                f"{p.words}]  {p.id}"
                for p in r.points
            ]
            _emit(args, r, "\n".join(lines) or "no virtual points", r.problems)
            return 0 if r.ok else 1
        if a == "check":
            c = ops.check_virtual_formula(
                conn, args.owner, args.formula, args.step, None, args.missing, args.brick_class
            )
            text = ""
            if c["ok"]:
                reads = ", ".join(f"{i['owner']}: {i['name']}" for i in c["inputs"])
                text = (
                    f"{c['formula']}\n  every {c['step_s']} s; reads {reads}; "
                    f"an input with no reading: {c['missing']}"
                )
                for n in c["notes"]:
                    text += "\n  " + n
            if args.json:
                print(json.dumps(c, default=str))
            else:
                print(text or "NOT USABLE:\n  " + "\n  ".join(c["problems"]))
            return 0 if c["ok"] else 1
        if a == "proposals":
            got = ops.virtual_total_proposals(conn, args.building)
            if args.json:
                print(json.dumps(got, default=str))
            else:
                for x in got["proposals"]:
                    unit = x["unit"] or "no unit"
                    print(f"{x['owner_name']}: {x['name']} [{unit}] = {x['formula']}")
                for n in got["notes"]:
                    print("  " + n)
                if not got["proposals"]:
                    print("nothing to propose")
            return 0
        if a == "run":
            v = virtual_calc_ops.run(conn, budget_s=args.seconds)
            lines = [
                f"{p.name}: "
                + (f"NOT WORKED OUT: {p.error}" if p.error else f"{p.samples:,} samples")
                + ("" if p.caught_up or p.error else "; more to do, the next run goes on")
                for p in v.points
            ]
            _emit(args, v, "\n".join(lines) or "no virtual point is published", v.problems)
            return 0 if v.ok else 1
        if a == "template":
            return _virtual_template(args, conn)
        if a == "missing":
            m = ops.set_virtual_missing(
                conn,
                args.missing,
                args.building,
                usage=not args.all_classes,
                by=args.by or "cli",
                commit=args.commit,
            )
            verb = "committed" if m.committed else "dry run (add --commit)"
            lines = [
                f"{x['owner']}: {x['name']}: {x['was']} -> {m.missing}  {x['id']}" for x in m.points
            ]
            lines += [f"left out: {x['owner']}: {x['name']}: {x['why']}" for x in m.skipped]
            lines += m.notes
            if m.points:
                lines.append(f"{len(m.points)} point(s) [{verb}]")
            _emit(args, m, "\n".join(lines), m.problems)
            return 0 if m.ok else 1
        if a == "detach":
            r = ops.detach_virtual_point(conn, args.point, by=args.by or "cli", commit=args.commit)
            verb = "committed" if r.committed else "dry run (add --commit)"
            _emit(args, r, "\n".join(r.notes) + f" [{verb}]", r.problems)
            return 0 if r.ok else 1
        if a == "remove":
            r = ops.remove_virtual_point(conn, args.point, by=args.by or "cli", commit=args.commit)
            verb = "committed" if r.committed else "dry run (add --commit)"
            _emit(args, r, f"{r.target.name if r.target else ''} removed [{verb}]", r.problems)
            return 0 if r.ok else 1
        r = ops.set_virtual_point(
            conn,
            args.point,
            owner=args.owner,
            brick_class=args.brick_class,
            name=args.name,
            unit=args.unit,
            formula=args.formula,
            step_s=args.step,
            missing=args.missing,
            by=args.by or "cli",
            commit=args.commit,
        )
        text = ""
        if r.ok:
            verb = "committed" if r.committed else "dry run (add --commit)"
            said = ", ".join(f"{k}: {v}" for k, v in r.after.items())
            who = r.target.name if r.target else args.name or "new virtual point"
            text = f"{who}: {said} [{verb}]"
            for n in r.notes:
                text += "\n  " + n
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def _virtual_template(args: argparse.Namespace, conn) -> int:
    """`plenum virtual template ...`: one virtual point for a kind of equipment."""
    t = args.template_action
    if t == "list":
        r = ops.virtual_templates(conn)
        lines = []
        for x in r.templates:
            step = f"every {x.step_s} s" if x.step_s else "step from its inputs"
            lines.append(
                f"{x.name}: for {x.for_label}, makes {x.point_name} [{x.unit or 'no unit'}; "
                f"{step}] = {x.formula}\n  {x.made} made, {x.could} more can have it, "
                f"{x.cannot} cannot  {x.id}"
            )
        _emit(args, r, "\n".join(lines) or "no templates", r.problems)
        return 0 if r.ok else 1
    if t == "apply":
        r = ops.apply_virtual_template(
            conn, args.template, args.building, args.only, by=args.by or "cli", commit=args.commit
        )
    elif t == "remove":
        r = ops.remove_virtual_template(
            conn, args.template, args.points, by=args.by or "cli", commit=args.commit
        )
    else:
        r = ops.set_virtual_template(
            conn,
            args.template,
            name=args.name,
            for_class=args.for_class,
            brick_class=args.brick_class,
            point_name=args.point_name,
            unit=args.unit,
            formula=args.formula,
            step_s=args.step,
            missing=args.missing,
            by=args.by or "cli",
            commit=args.commit,
        )
    lines = []
    if r.ok:
        verb = "committed" if r.committed else "dry run (add --commit)"
        said = ", ".join(f"{n} {k}" for k, n in r.counts.items())
        lines.append(f"{r.template.name}: {said or t} [{verb}]")
        words = {
            "will": "gets the point" if r.committed else "will get the point",
            "has": "has it already",
            "cannot": "cannot",
            "changed": "changed",
            "same": "as it was",
            "kept": "kept as it was",
        }
        for p in r.places:
            where = f"{p.building}/{p.equipment}" if p.building else p.equipment
            lines.append(f"  {where}: {words[p.state]}{': ' + p.why if p.why else ''}")
        lines.extend("  " + n for n in r.notes)
    _emit(args, r, "\n".join(lines), r.problems)
    return 0 if r.ok else 1


def cmd_points(args: argparse.Namespace) -> int:
    """Data integration: every point of a building, and a point's adjustment."""
    with connect(args.database_url) as conn:
        if args.action == "list":
            r = ops.model_points(
                conn,
                args.building,
                args.query,
                "unit" if args.no_unit else None,
                limit=args.limit,
                compact=args.compact,
            )
            if args.compact:
                lines = [f"{p.id}  {p.name}  {p.curie}  {p.unit or 'no unit'}" for p in r.points]
            else:
                lines = [
                    f"{p.owner}: {p.name}  [{p.unit or 'no unit'}"
                    + (f"; {p.adjustment}" if p.adjustment else "")
                    + (
                        "; running total"
                        if p.totalized
                        else "; running total not decided"
                        if p.totalized is None
                        else ""
                    )
                    + f"; {p.store}]  {p.device or ''} {p.device_name or ''}  {p.id}"
                    for p in r.points
                ]
            if r.ok:
                lines.append(
                    f"{r.total} point(s)"
                    + (f", {r.no_unit} with no unit" if r.no_unit else "")
                    + (f", {r.held} held from the store" if r.held else "")
                    + (f"; showing {len(r.points)}" if len(r.points) < r.total else "")
                )
            _emit(args, r, "\n".join(lines), r.problems)
            return 0 if r.ok else 1
        if args.action == "set":
            r = ops.set_points(
                conn,
                args.points,
                brick_class=args.brick_class,
                unit=args.unit,
                no_unit=args.no_unit,
                totalized=args.totalized,
                by=args.by or "cli",
                commit=args.commit,
            )
            verb = "committed" if r.committed else "dry run (add --commit)"
            _emit(
                args,
                r,
                f"{len(r.changed)} point(s) changed, {r.unchanged} already so [{verb}]",
                r.problems,
            )
            return 0 if r.ok else 1
        if args.action == "attention":
            a = ops.needs_attention(conn, args.building)
            lines = []
            for g in a.groups:
                first = g.lines[0]
                more = f" (and {len(g.lines) - 1} more like it)" if len(g.lines) > 1 else ""
                why = f" [{first.suggest['why']}]" if g.kind == "unit" and first.suggest else ""
                lines.append(f"{first.text} {first.ask}{why}{more}")
            if a.ok:
                c = a.counts
                lines.append(
                    f"{c.get('type', 0)} may be the wrong type, {c.get('setpoint', 0)} "
                    f"setpoint(s) not matched to a sensor, {c.get('unit', 0)} with no unit"
                    + (
                        f"; {a.not_asked} counted that have no unit by nature"
                        if a.not_asked
                        else ""
                    )
                    + (f"; {len(a.left)} left as they are" if a.left else "")
                )
            _emit(args, a, "\n".join(lines), a.problems)
            return 0 if a.ok else 1
        if args.action == "history":
            h = ops.point_history(conn, args.point)
            lines = []
            for s in h.stretches:
                start = "the first sample" if s.from_first else f"{s.after:%Y-%m-%d %H:%M} UTC"
                end = f"to {s.through:%Y-%m-%d %H:%M} UTC" if s.through else "on"
                lines.append(f"from {start} {end}: {s.words or 'as the device sends it'}")
            for c in h.corrections:
                since = f"{c.since:%Y-%m-%d %H:%M} UTC" if c.since else "the first sample"
                lines.append(
                    f"corrected {c.at:%Y-%m-%d %H:%M} by {c.by or '?'}: {c.samples:,} samples "
                    f"from {since} to {c.words or 'as the device sends it'} [{c.state}]  {c.id}"
                )
            if h.ok:
                lines.append(
                    "earlier samples can be corrected (points correct)"
                    if h.can_correct
                    else f"nothing to correct: {h.why_not}"
                )
            _emit(args, h, "\n".join(lines), h.problems)
            return 0 if h.ok else 1
        if args.action in ("correct", "undo-correction"):
            if args.action == "correct":
                since = dt.datetime.fromisoformat(args.since) if args.since else None
                c = ops.correct_history(
                    conn, args.point, since=since, by=args.by or "cli", commit=args.commit
                )
            else:
                c = ops.undo_history(conn, args.id, by=args.by or "cli", commit=args.commit)
            verb = "committed" if c.committed else "dry run (add --commit)"
            since = f"{c.since:%Y-%m-%d %H:%M} UTC" if c.since else "the first sample"
            text = f"{c.point}: {c.samples:,} samples from {since} [{verb}]"
            if c.note:
                text += "\n  " + c.note
            _emit(args, c, text if c.ok else "", c.problems)
            return 0 if c.ok else 1
        r = ops.adjust_point(
            conn,
            args.point,
            multiply=args.multiply,
            divide=args.divide,
            add=args.add,
            convert_from=args.convert_from,
            convert_to=args.convert_to,
            by=args.by or "cli",
            commit=args.commit,
        )
        text = ""
        if r.ok:
            verb = "committed" if r.committed else "dry run (add --commit)"
            text = f"{r.target.name}: {r.after['adjustment'] or 'as the device sends it'}"
            if "reads" in r.after:
                text += (
                    f"; its latest sample ({r.after['device_sent']} from the device) reads "
                    f"{r.after['reads']:g} {r.after['unit'] or ''}".rstrip()
                    + f", was {r.before['reads']:g} {r.before['unit'] or ''}".rstrip()
                )
            text += f" [{verb}]"
            for n in r.notes:
                text += "\n  " + n
        _emit(args, r, text, r.problems)
        return 0 if r.ok else 1


def cmd_build_mapping(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.build_mapping(
            conn, args.scope, args.name, args.source, args.file, commit=not args.dry_run
        )
    head = f"saved as {r.name!r}" if r.saved else "dry run (not saved)"
    text = f"{head}: hierarchy {' > '.join(r.hierarchy) or '-'}; columns {len(r.columns_used)}"
    if not args.json:
        text += "\n" + r.toml
    _emit(args, r, text, r.problems)
    return 0 if not r.problems else 1


def cmd_mappings(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        r = ops.mappings(conn)
    lines = [
        f"  {m.name:<28} {m.origin:<8} {m.source_system:<10} {len(m.columns)} columns"
        for m in r.mappings
    ]
    _emit(args, r, "\n".join(lines) if lines else "(no mappings)")
    return 0


def _write_verb(r) -> str:
    return "written" if r.committed else "dry run"


def cmd_node(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        if args.action == "register":
            r = ops.register_node(conn, args.code, args.label, args.host, commit=not args.dry_run)
            _emit(args, r, f"node {args.code}: {r.after} [{_write_verb(r)}]", r.problems)
            return 0 if r.ok else 1
        if args.action == "set":
            r = ops.set_node(conn, args.code, args.label, args.host, commit=not args.dry_run)
            _emit(
                args, r, f"node {args.code}: {r.before} -> {r.after} [{_write_verb(r)}]", r.problems
            )
            return 0 if r.ok else 1
        if args.action == "token":
            return _node_token(args, conn)
        if args.action == "revoke":
            r = credential_ops.revoke_tokens(conn, args.code, actor=_cli_actor())
            _emit(args, r, f"node {args.code}: tokens revoked", r.problems)
            return 0 if r.ok else 1
        if args.action == "tokens":
            r = credential_ops.tokens(conn, args.code)
            lines = [
                f"{t.node:<12} {t.prefix}…  issued {t.created_at:%Y-%m-%d %H:%M}"
                f" by {t.created_by or '-'}"
                f"  last used {t.last_used_at or 'never'}"
                f"  {'REVOKED ' + str(t.revoked_at) if t.revoked_at else 'active'}"
                for t in r.tokens
            ]
            _emit(args, r, "\n".join(lines) or "no tokens")
            return 0
        r = ops.nodes(conn)
    lines = [
        f"{n.code:<12} {n.label:<24} conn {n.connections:>4} ({n.enabled} enabled)  "
        f"points {n.bound_points:>5}  last {n.last_sample_at or '-'}  24h {n.samples_24h}"
        for n in r.nodes
    ]
    _emit(args, r, "\n".join(lines) or "no nodes")
    return 0


def _cli_actor() -> str:
    import getpass

    try:
        return f"cli:{getpass.getuser()}"
    except Exception:  # noqa: BLE001 - no user name is not an error here
        return "cli"


def _node_token(args: argparse.Namespace, conn) -> int:
    """Issue a node token. Printed once (or written to --out, mode 600);
    Plenum keeps only its hash. Issuing revokes the node's earlier tokens."""
    out = Path(args.out) if args.out else None
    if out is not None and out.exists() and not args.force:
        print(f"{out} exists; --force to replace it", file=sys.stderr)
        return 1
    r = credential_ops.issue_token(conn, args.code, actor=_cli_actor())
    if not r.ok:
        _emit(args, r, f"node {args.code}: no token", r.problems)
        return 1
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(r.token + "\n")
        os.chmod(out, 0o600)
        print(f"node {r.node}: token {r.prefix}… written to {out} (mode 600)", file=sys.stderr)
    else:
        print(r.token)
        print(
            f"node {r.node}: token {r.prefix}… — shown once; install it on the node "
            "(runbook §8.6). Plenum keeps only its hash.",
            file=sys.stderr,
        )
    if r.revoked:
        print(f"  {r.revoked} earlier token(s) revoked", file=sys.stderr)
    return 0


def _read_secret(args: argparse.Namespace) -> str:
    """From stdin when piped (--stdin), else a hidden prompt, asked twice.
    Never from an argument: that would land in shell history and `ps`."""
    import getpass

    if args.stdin or not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass(f"secret for {args.name}: ")
    if getpass.getpass("again: ") != first:
        raise SystemExit("the two entries differ; nothing was saved")
    return first


def _new_password(prompt: str) -> str:
    import getpass

    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass(prompt)
    if len(first) < user_ops.MIN_PASSWORD:
        raise SystemExit(
            f"the password must be at least {user_ops.MIN_PASSWORD} characters; nothing was saved"
        )
    if getpass.getpass("again: ") != first:
        raise SystemExit("the two entries differ; nothing was saved")
    return first


def cmd_user(args: argparse.Namespace) -> int:
    """Accounts for the web app. Run on the host: the first admin is made
    here, and this is the way back in if every admin is locked out."""
    with connect(args.database_url) as conn:
        a = args.action
        if a == "add":
            r = user_ops.add_user(
                conn,
                args.username,
                _new_password(f"password for {args.username}: "),
                args.role,
                args.name,
                actor=_cli_actor(),
            )
            _emit(args, r, f"user {r.username}: added as {args.role}", r.problems)
            return 0 if r.ok else 1
        if a == "set":
            disabled = True if args.disable else (False if args.enable else None)
            r = user_ops.set_user(
                conn, args.username, args.role, disabled, args.name, actor=_cli_actor()
            )
            _emit(args, r, f"user {r.username}: changed", r.problems)
            return 0 if r.ok else 1
        if a == "password":
            r = user_ops.set_password(
                conn,
                args.username,
                _new_password(f"new password for {args.username}: "),
                actor=_cli_actor(),
            )
            _emit(args, r, f"user {r.username}: password reset; sessions ended", r.problems)
            return 0 if r.ok else 1
        if a == "logout":
            r = user_ops.revoke_sessions(conn, args.username, actor=_cli_actor())
            _emit(args, r, f"user {r.username}: sessions ended", r.problems)
            return 0 if r.ok else 1
        if a == "events":
            r = user_ops.auth_events(conn, args.username, args.limit)
            lines = [
                f"{e.at:%Y-%m-%d %H:%M:%S}  {e.action:<16} {e.username or '-':<14} "
                f"{e.ip or '-':<15} {e.actor or ''}  {e.detail or ''}"
                for e in r.events
            ]
            _emit(args, r, "\n".join(lines) or "no events")
            return 0
        r = user_ops.users(conn)
    lines = [
        f"{u.username:<16} {u.role:<9} {'DISABLED' if u.disabled else 'active':<9} "
        f"last sign-in {u.last_login_at or 'never'}  sessions {u.sessions}"
        for u in r.users
    ]
    _emit(
        args,
        r,
        "\n".join(lines) or "no users — add the first admin: plenum user add NAME --role admin",
    )
    return 0


def cmd_units(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        if args.map:
            raw, _, unit = args.map.partition("=")
            r = ops.map_unit(conn, raw, unit, by=_cli_actor(), commit=not args.dry_run)
            _emit(
                args,
                r,
                f"{r.raw!r} means {r.unit}: {r.points} learned point(s), {r.model_points} model "
                f"point(s) [{_write_verb(r)}]",
                r.problems,
            )
            return 0 if r.ok else 1
        if args.unmapped:
            r = ops.unmapped_units(conn)
            lines = [
                f"{u.raw:<32} {u.points:>6} point(s) on {u.devices} device(s)" for u in r.unmapped
            ]
            _emit(args, r, "\n".join(lines) or "every unit a source reports is mapped")
            return 0
        r = ops.units(conn, args.query, args.limit)
    lines = [f"{u.symbol:<10} {u.name:<40} {u.quantity}" for u in r.units]
    _emit(args, r, "\n".join(lines) or "no unit matches")
    return 0


def _mech_tree(r: ops.MechanicalResult) -> str:
    """The mechanical model as an indented, top-down tree: `+` a part, `>`
    something fed, `<` the space that feeds it, `on` the loops it is on. An
    equipment fed twice shows under both; one already shown on the way down
    is marked and not opened again."""
    by_id = {e.id: e for e in r.equipment}
    lines: list[str] = []

    def show(eid: str, depth: int, mark: str, path: tuple[str, ...]) -> None:
        e = by_id[eid]
        again = eid in path
        where = f"  @ {e.located_in.name}" if e.located_in and depth == 0 else ""
        # from another building, reached by this one's links: with its building in front
        shown = (
            with_building(e.name, getattr(e.building, "code", None), e.building.name)
            if e.edge and e.building
            else e.name
        )
        spaces = [f.name for f in e.fed_by if f.kind == "location"]
        if spaces:  # the exhaust side: a room feeds the box
            where += "  < " + ", ".join(spaces)
        if e.loops:
            where += "  on " + ", ".join(x.name for x in e.loops)
        lines.append(
            f"{'  ' * depth}{mark}{shown}  [{e.label}]{where}{'  (loop)' if again else ''}"
        )
        if again:
            return
        for p in e.parts:
            if p.id in by_id:
                show(p.id, depth + 1, "+ ", (*path, eid))
        for f in e.feeds:
            if f.kind == "equipment" and f.id in by_id:
                show(f.id, depth + 1, "> ", (*path, eid))
            elif f.kind == "location":
                lines.append(f"{'  ' * (depth + 1)}> {f.name}  [{f.label}]")

    for root in r.roots:
        show(root, 0, "", ())
    return "\n".join(lines)


def cmd_mech(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        a = args.action
        if a == "tree":
            r = ops.mechanical(conn, under=args.under)
            _emit(args, r, _mech_tree(r) or "no equipment yet: plenum mech add NAME --class …")
            return 0
        if a == "fed-by":
            r = ops.fed_by(conn, args.target)
            lines = [" <- ".join([r.target.name, *(x.name for x in c)]) for c in r.chains]
            lines += [" -> ".join([r.target.name, *(x.name for x in c)]) for c in r.feeds]
            _emit(args, r, "\n".join(lines) or f"nothing feeds {r.target.name}")
            return 0
        if a == "loops":
            r = ops.mechanical(conn, under=args.under)
            by_id = {c.id: c for c in r.collections}
            lines: list[str] = []

            def loop(c, depth: int) -> None:
                # a loop across buildings shows each equipment with its building
                # in front (0.45.0, `plenum.ops.shown`): "B12 CH1, B14 CH1"
                names = ", ".join(c.member_names) or "nothing on it yet"
                on = f": {names}" if c.is_loop else ""
                lines.append(f"{'  ' * depth}{c.name}  [{c.label}]{on}")
                for child in c.loops:
                    if child.id in by_id:
                        loop(by_id[child.id], depth + 1)

            for c in r.collections:
                if c.part_of is None or c.part_of.id not in by_id:
                    loop(c, 0)
            _emit(args, r, "\n".join(lines) or "no loops or systems yet: plenum mech add-loop …")
            return 0
        if a == "classes":
            r = ops.brick_classes(conn, args.kind, args.query, args.limit, args.under)
            lines = [f"{c.curie:<48} {c.label}" for c in r.classes]
            if not lines and r.message:  # 0.45.0: no such class, and the nearest ones
                lines = [r.message]
                if r.suggestions:
                    lines.append("use one of these:")
                    lines += [f"  {c.curie:<46} {c.label}" for c in r.suggestions]
            elif not lines:
                lines = [
                    "no class matches"
                    if r.loaded
                    else "no class matches: Brick is not loaded (plenum brick-load)"
                ]
            _emit(args, r, "\n".join(lines))
            return 0
        if a == "import":

            def pairs(items: list[str] | None, flag: str) -> dict[str, str]:
                out = {}
                for item in items or []:
                    key, sep, value = item.partition("=")
                    if not sep or not key.strip() or not value.strip():
                        raise SystemExit(f"{flag} takes KEY=VALUE, not {item!r}")
                    out[key.strip()] = value.strip()
                return out

            r = ops.import_equipment(
                conn,
                args.file,
                columns=pairs(args.column, "--column"),
                types=pairs(args.type, "--type"),
                defaults=pairs(args.default, "--default"),
                exhaust_prefixes=pairs(args.exhaust_prefix, "--exhaust-prefix"),
                by=_cli_actor(),
                commit=args.commit,
                show=args.show,
                source=args.source,
            )
            done = "built" if r.committed else "dry run" if r.ok else "not built"
            lines = [
                f"{done}: {r.ready.have} of {r.ready.population} rows ready — "
                f"{r.created} new, {r.updated} added to, {r.unchanged} unchanged; "
                f"{r.exhaust_created} exhaust partners, {r.links} links, "
                f"{r.historian_ids} Historian IDs, {r.attributes} facts"
            ]
            lines += [f"  {n:>5}  {curie}" for curie, n in r.by_type.items()]
            for u in r.unresolved_types:
                might = ", ".join(c["curie"] for c in u.candidates) or "no class by that name"
                lines.append(
                    f"type {u.value!r} ({u.rows} rows): --type '{u.value}=CLASS' ({might})"
                )
            lines += [
                f"row {x.row} {x.name}: {'; '.join(x.problems)}" for x in r.rows if x.problems
            ]
            lines += r.notes
            if r.ok and not r.committed:
                lines.append("add --commit to build it")
            _emit(args, r, "\n".join(lines), r.problems)
            return 0 if r.ok else 1
        kw = {"by": _cli_actor(), "commit": not args.dry_run}
        if a == "add":
            r = ops.add_equipment(
                conn,
                args.name,
                args.brick_class,
                args.part_of,
                args.fed_by,
                args.located_in,
                args.on,
                **kw,
            )
            text = f"added {args.name}"
        elif a == "add-loop":
            r = ops.add_collection(
                conn, args.name, args.brick_class, args.system, args.located_in, **kw
            )
            text = f"added {args.name}"
        elif a == "set":
            r = ops.set_equipment(
                conn, args.target, args.brick_class, args.located_in, args.no_location, **kw
            )
            text = f"changed {args.target}: {r.after}"
        elif a in ("link", "unlink"):
            fn = ops.relate if a == "link" else ops.unrelate
            more = {"medium": args.medium} if a == "link" and args.medium else {}
            r = fn(
                conn, args.subject, "hasPart" if args.part else "feeds", args.object, **kw, **more
            )
            verb = "has as a part" if args.part else "feeds"
            text = f"{args.subject} {'' if a == 'link' else 'no longer '}{verb} {args.object}"
        elif a == "connect-loops":
            r = ops.connect_loops(
                conn, args.loop, args.supplied_by, args.via, direction=args.direction, **kw
            )
            via = ", ".join(r.after.get("via", [])) if r.after else ""
            text = {
                "supplies": f"{args.loop} supplies {args.supplied_by}",
                "both": f"{args.loop} and {args.supplied_by} supply each other",
            }.get(args.direction or "", f"{args.loop} takes its water from {args.supplied_by}")
            text += f" across {via}"
            text += "".join(f"\n  {n}" for n in r.notes)
        elif a == "service":
            r = ops.set_service(
                conn,
                args.target,
                args.status,
                args.date,
                args.note,
                include_parts=not args.no_parts,
                **kw,
            )
            lines = [
                f"{c.name}{' (part)' if c.part else ''}: {args.status.replace('_', ' ')} "
                f"from {r.after.get('date')}, {c.points} point(s)"
                for c in r.changes
            ]
            lines += [f"{n}: already so" for n in r.unchanged]
            text = "\n".join(lines + r.notes)
        elif a == "generation":
            r = ops.set_meter_generation(conn, args.meter, args.generation == "yes", **kw)
            text = f"{args.meter}: measures what the site " + (
                "produces" if args.generation == "yes" else "uses"
            )
        elif a == "loop-direction":
            r = ops.set_loop_direction(conn, args.loop, args.other, args.direction, **kw)
            text = f"{args.loop} and {args.other}: " + str((r.after or {}).get("direction", ""))
            text += "".join(f"\n  {n}" for n in r.notes)
        elif a == "medium":
            r = ops.set_medium(conn, args.subject, args.object, args.medium, **kw)
            now = (r.after.get("feeds") or {}).get("medium")
            text = f"{args.subject} feeds {args.object}: " + (now or "no medium recorded")
        else:  # pragma: no cover - argparse refuses anything else
            raise ValueError(a)
        _emit(args, r, f"{text} [{'written' if r.committed else 'dry run'}]", r.problems)
        return 0 if r.ok else 1


def cmd_secrets(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        a = args.action
        if a == "init":
            r = credential_ops.init_key(conn, actor=_cli_actor())
            _emit(
                args,
                r,
                f"master key {r.kid} at {r.path}" + "".join("\n  " + n for n in r.notes),
                r.problems,
            )
            return 0 if r.ok else 1
        if a == "status":
            st = credential_ops.key_status(conn)
            if args.json:
                print(json.dumps(st, indent=2))
            else:
                print(
                    f"master key: {'OK ' + st.get('kid', '') if st['ok'] else 'NOT USABLE'}"
                    f"  ({'sealed by systemd' if st['sealed'] else st['path']})"
                )
                if st.get("problem"):
                    print("  " + st["problem"])
            return 0 if st["ok"] else 1
        if a == "rotate-key":
            r = credential_ops.rotate_key(
                conn, actor=_cli_actor(), out=Path(args.out) if args.out else None
            )
            _emit(
                args,
                r,
                f"master key now {r.kid}; {r.rewrapped} credential(s) re-wrapped"
                + "".join("\n  " + n for n in r.notes),
                r.problems,
            )
            return 0 if r.ok else 1
        if a == "set":
            r = credential_ops.set_credential(
                conn,
                args.name,
                _read_secret(args),
                args.kind,
                args.username,
                args.description,
                actor=_cli_actor(),
                source_kind=args.source,
            )
            _emit(args, r, f"credential {r.name}: {r.action} [{_write_verb(r)}]", r.problems)
            return 0 if r.ok else 1
        if a == "update":
            r = credential_ops.update_credential(
                conn, args.name, args.username, args.description, actor=_cli_actor()
            )
            _emit(args, r, f"credential {r.name}: updated", r.problems)
            return 0 if r.ok else 1
        if a == "remove":
            r = credential_ops.remove_credential(conn, args.name, actor=_cli_actor())
            _emit(args, r, f"credential {r.name}: removed", r.problems)
            return 0 if r.ok else 1
        if a == "events":
            r = credential_ops.credential_events(conn, args.credential, args.node, args.limit)
            lines = [
                f"{e.at:%Y-%m-%d %H:%M:%S}  {e.action:<12} {e.credential or '-':<16} "
                f"{e.node or '-':<8} {e.actor or '-'}  {e.detail or ''}"
                for e in r.events
            ]
            _emit(args, r, "\n".join(lines) or "no events")
            return 0
        r = credential_ops.credentials(conn)
    lines = [
        f"{c.name:<20} {c.source_kind:<13} {c.kind:<11} {c.username or '-':<16} "
        f"used by {c.used_by:>4}"
        f" {'(' + ', '.join(c.nodes) + ')' if c.nodes else '':<12} updated {c.updated_at:%Y-%m-%d}"
        for c in r.credentials
    ]
    _emit(args, r, "\n".join(lines) or "no credentials")
    return 0


def cmd_conn(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        if args.action == "import":
            routers = {}
            for item in args.router or []:
                net, _, ip = item.partition("=")
                routers[int(net)] = ip
            columns = {}
            for item in args.column or []:
                ours, _, theirs = item.partition("=")
                columns[ours] = theirs
            r = ops.import_devices(
                conn,
                args.node,
                args.file,
                args.prefix,
                args.tuning,
                routers,
                columns or None,
                commit=not args.dry_run,
                kind=args.kind,
                credentials=dict(i.partition("=")[::2] for i in (args.credential or [])) or None,
            )
            verb = "written" if r.committed else "dry run"
            _emit(
                args,
                r,
                f"{r.created} created, {r.updated} updated, {r.route_unknown} without a router "
                f"[{verb}]; " + "; ".join(r.notes),
                r.problems,
            )
            return 0 if r.ok else 1
        if args.action == "add":
            r = ops.add_connection(
                conn,
                args.node,
                args.kind,
                args.label,
                args.address,
                args.device_path,
                args.instance,
                args.group,
                args.tuning,
                commit=not args.dry_run,
            )
            _emit(args, r, f"connection {args.label}: {r.after} [{_write_verb(r)}]", r.problems)
            return 0 if r.ok else 1
        if args.action == "set":
            enabled = True if args.enable else (False if args.disable else None)
            r = ops.set_connection(
                conn,
                args.connection,
                args.tuning,
                enabled,
                args.group,
                address=args.address,
                credential=args.credential,
                commit=not args.dry_run,
            )
            _emit(
                args, r, f"connection {args.connection}: {r.after} [{_write_verb(r)}]", r.problems
            )
            return 0 if r.ok else 1
        if args.action == "remove":
            r = ops.remove_connection(conn, args.connection, commit=not args.dry_run)
            _emit(
                args, r, f"removed {r.before} [{_write_verb(r)}]; " + "; ".join(r.notes), r.problems
            )
            return 0 if r.ok else 1
        if args.action == "ping":
            r = ops.ping_devices(
                conn, args.connection, args.local_address or None, timeout_s=args.timeout
            )
            lines = [
                f"  {x['connection']}: "
                + (f"ok {x['ms']} ms — {x['detail']}" if x["ok"] else f"FAILED {x['detail']}")
                for x in r.results
            ]
            _emit(
                args,
                r,
                f"ping {r.answered} answered, {r.failed} failed of {r.requested}\n"
                + "\n".join(lines),
                r.problems,
            )
            return 0 if r.ok and not r.failed else 1
        if args.action == "learn" and (args.node or not args.connection):
            r = ops.learn_devices(
                conn,
                args.connection or None,
                args.node,
                args.group,
                args.unlearned_only,
                args.local_address,
                args.timeout,
                limit=args.limit,
                commit=not args.dry_run,
            )
            lines = [
                f"  {x['connection']}: "
                + (
                    f"{x['created']} new, {x['updated']} refreshed, {x['missing']} missing"
                    if x["ok"]
                    else f"FAILED {x['problem']}"
                )
                for x in r.results
            ]
            tail = f"; {len(r.remaining)} more beyond --limit" if r.remaining else ""
            _emit(
                args,
                r,
                f"learn {r.learned} ok, {r.failed} failed of {r.requested}{tail} "
                f"[{_write_verb(r)}]\n" + "\n".join(lines),
                r.problems,
            )
            return 0 if r.ok and not r.failed else 1
        if args.action == "learn":
            r = ops.learn_device(
                conn, args.connection[0], args.local_address, args.timeout, commit=not args.dry_run
            )
            _emit(
                args,
                r,
                f"learn {r.connection}: {r.created} new, {r.updated} refreshed, "
                f"{r.missing} missing "
                f"[{_write_verb(r)}]",
                r.problems,
            )
            return 0 if r.ok else 1
        if args.action == "points":
            r = ops.learned_points(conn, args.connection)
            lines = [
                f"{p.id}  {p.name:<28} {p.external_id:<22} {p.kind or '-':<7} {p.unit or '-':<18} "
                f"{'rw' if p.writable else 'ro'} {'bound' if p.bound_to else ''}"
                f"{' MISSING' if p.missing else ''}"
                for p in r.points
            ]
            _emit(args, r, f"{r.connection}: {len(r.points)} learned point(s)\n" + "\n".join(lines))
            return 0
        if args.action == "export-config":
            r = ops.export_volttron_config(conn, args.node, args.out, args.timezone)
            _emit(
                args,
                r,
                f"{len(r.devices)} device config(s), {len(r.deleted)} withdrawn, "
                f"{len(r.skipped)} skipped (nothing bound) -> {r.script}",
            )
            return 0
        if args.action == "tuning":
            if args.tuning_action == "add":
                r = ops.add_tuning(
                    conn, args.kind, args.name, args.interval, args.cov, commit=not args.dry_run
                )
                _emit(args, r, f"tuning {args.name}: {r.after} [{_write_verb(r)}]", r.problems)
                return 0 if r.ok else 1
            if args.tuning_action == "assign":
                r = ops.assign_tuning(conn, args.connections, args.profile, commit=not args.dry_run)
                _emit(args, r, f"assign {args.profile}: {r.after} [{_write_verb(r)}]", r.problems)
                return 0 if r.ok else 1
            r = ops.tuning_profiles(conn, args.kind)
            lines = [
                f"{t.kind:<13} {t.name:<16} every {t.interval_s:>5}s "
                f"{'COV' if t.use_cov else '   '} {t.connections} connection(s)"
                for t in r.profiles
            ]
            _emit(args, r, "\n".join(lines) or "no tuning profiles")
            return 0
        if args.action == "maintain":
            r = ops.maintain(conn, args.days_ahead, args.keep_days)
            _emit(
                args,
                r,
                f"partitions: {r.partitions_created} created, {r.partitions_dropped} dropped "
                f"(keeping {r.keep_days} days, from {r.keep_from})"
                + (
                    f"; {r.partitions_trimmed} older days still hold samples not in the "
                    f"data foundation ({r.rows_deleted} sent samples deleted from them)"
                    if r.partitions_trimmed
                    else ""
                )
                + ("; no data foundation, so by age alone" if r.by_age else ""),
            )
            return 0
        r = ops.connections(conn, args.node, args.group)
    lines = [
        f"{c.node:<8} {c.group or '-':<16} {c.label:<24} {c.kind:<7} {c.address:<20} "
        f"{c.device_instance if c.device_instance is not None else '-':<8} {c.tuning:<10} "
        f"learned {c.learned_points:>4} bound {c.bound_points:>4} "
        f"{'' if c.enabled else 'DISABLED '}last {c.last_sample_at or '-'}"
        for c in r.connections
    ]
    _emit(args, r, "\n".join(lines) or "no connections")
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    from plenum.web import serve

    serve(args.database_url, host=args.host, port=args.port)
    return 0


def cmd_mcp_builds(args: argparse.Namespace) -> int:
    with connect(args.database_url) as conn:
        if args.state:
            ops.set_mcp_builds(conn, args.state == "on")
        allowed = ops.mcp_builds_allowed(conn)
    print(
        "builds over MCP: on — a connected client may change the model"
        if allowed
        else "builds over MCP: off — a connected client reads and dry-runs only"
    )
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """A made-up building in an empty Plenum, to look around (docs/demo.md)."""
    from plenum.ops import demo as demo_ops

    if args.what == "values":
        return _demo_values(args)
    with connect(args.database_url) as conn:
        d = demo_ops.demo(conn, commit=args.commit)
    lines = ["built:" if d.committed else "would build:"]
    lines += [f"  {m}" for m in d.made] + d.notes
    if d.ok and not d.committed:
        lines.append("(dry run; --commit to build it)")
    elif d.committed:
        lines.append(
            "Next: `plenum user add NAME --role admin` if you have no user yet, then "
            "`plenum web` and open Spatial."
        )
    _emit(args, d, "\n".join(lines), d.problems)
    return 0 if d.ok else 1


def _demo_values(args: argparse.Namespace) -> int:
    """Made-up values for the sample building's points (docs/demo.md)."""
    from plenum.ops import demo_values

    with connect(args.database_url) as conn:
        v = demo_values.simulate(conn, commit=args.commit, days=args.days)
    if v.first is None:
        text = "\n".join(v.notes)
    else:
        text = (
            f"{'wrote' if v.committed else 'would write'} {v.samples:,} made-up samples of "
            f"{v.points} points, {v.first:%Y-%m-%d %H:%M} to {v.last:%Y-%m-%d %H:%M} UTC"
        )
        if v.started:
            text += "\nplanted in them, for Data quality to find:"
            text += "".join(f"\n  {f}" for f in v.faults)
        text += "".join(f"\n{n}" for n in v.notes)
        if not v.committed:
            text += "\n(dry run; --commit to write them)"
    _emit(args, v, text if v.ok else "", v.problems)
    return 0 if v.ok else 1


def cmd_backup(args: argparse.Namespace) -> int:
    """Write the whole database to one file (docs/backup.md)."""
    from plenum.ops import backup as backup_ops

    try:
        with connect(args.database_url) as conn:
            b = backup_ops.backup(
                conn, args.database_url, args.to, args.keep, without_samples=args.without_samples
            )
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    lines = []
    if b.ok:
        lines.append(f"wrote {b.file} ({backup_ops._size(b.bytes)}, {b.seconds:.1f} s)")
        lines += [f"removed {old}" for old in b.removed]
        lines += b.notes
    _emit(args, b, "\n".join(lines), b.problems)
    return 0 if b.ok else 1


def cmd_restore(args: argparse.Namespace) -> int:
    """Put a backup back (docs/backup.md). A dry run unless --commit."""
    from plenum.ops import backup as backup_ops

    try:
        r = backup_ops.restore(
            args.database_url, args.file, replace=args.replace, commit=args.commit
        )
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    lines = [f"{r.file}: taken {r.taken_at}, migration {r.migration}"]
    if r.replaces:
        lines.append(f"the database holds Plenum now ({', '.join(r.replaces)}): it is replaced")
    else:
        lines.append("the database holds no Plenum now")
    if r.committed:
        lines.append("restored")
    elif r.ok:
        lines.append("(dry run; --commit to restore)")
    lines += r.notes
    _emit(args, r, "\n".join(lines), r.problems)
    return 0 if r.ok else 1


def cmd_upgrade(args: argparse.Namespace) -> int:
    """`plenum upgrade` (docs/runbook.md, Upgrading). Each step is printed as
    it ends. Exit 0: done (or the dry run); 1: refused or a step failed;
    2: done, with steps left to do by hand."""
    if not args.json:
        print(
            "Upgrading Plenum"
            + (f" from {args.from_dir}" if args.from_dir else "")
            + ("" if args.commit else " (dry run: nothing is changed)")
        )
    r = upgrade_ops.upgrade(
        version=args.version,
        from_dir=args.from_dir,
        commit=args.commit,
        force=args.force,
        restart=args.restart,
        web_service=args.service,
        node_service=args.node_service,
        node_venvs=args.node_venv,
        database_url=args.database_url,
        say=(lambda line: None) if args.json else print,
    )
    if args.json:
        print(json.dumps(r.to_dict(), indent=2, default=str))
    else:
        for line in r.problems:
            print(f"Stopped: {line}", file=sys.stderr)
        if r.by_hand:
            print("To do by hand:")
            for c in r.by_hand:
                print(f"  {c}")
        for line in r.notes:
            print(f"Note: {line}")
        if r.committed and not r.problems:
            print(f"Plenum {r.version} is installed.")
    if r.problems:
        return 1
    return 2 if r.committed and r.by_hand else 0


def cmd_serve(args: argparse.Namespace) -> int:
    from plenum.mcp_server import serve

    if args.transport != "stdio":
        print(
            "the MCP server over HTTP is served by `plenum web` at /mcp, and needs an "
            "access token (Settings, or `plenum token add`). `plenum serve` is stdio only.",
            file=sys.stderr,
        )
        return 2
    serve(args.database_url, lite=args.lite)
    return 0


def _token_line(t) -> str:
    state = "active" if t.active else ("revoked" if t.revoked_at else "expired or disabled")
    used = f"{t.last_used_at:%Y-%m-%d}" if t.last_used_at else "never used"
    return (
        f"{t.id}  {t.username:<14} {t.prefix}…  {t.name}  "
        f"[{state}; expires {t.expires_at:%Y-%m-%d}; {used}]"
    )


def cmd_token(args: argparse.Namespace) -> int:
    """Access tokens for the MCP endpoint over HTTP (/mcp). Run on the host."""
    with connect(args.database_url) as conn:
        if args.action == "add":
            r = user_ops.create_token(conn, args.username, args.name, args.days, actor=_cli_actor())
            text = ""
            if r.ok:
                text = (
                    f"token for {args.username} ({args.name}), expires "
                    f"{r.token.expires_at:%Y-%m-%d}. It is shown once:\n{r.secret}"
                )
            _emit(args, r, text, r.problems)
            return 0 if r.ok else 1
        if args.action == "revoke":
            r = user_ops.revoke_token(conn, args.id, actor=_cli_actor())
            _emit(args, r, "token revoked", r.problems)
            return 0 if r.ok else 1
        listed = user_ops.tokens(conn, args.username)
        _emit(args, listed, "\n".join(_token_line(t) for t in listed.tokens) or "no tokens")
        return 0


_TZ_HELP = (
    "where hour and weekday in the condition are read: an IANA time zone, such as America/Chicago"
)


def _learn(x: argparse.ArgumentParser) -> None:
    """A check that learns what is usual for each point, in place of a condition (0.37.0)."""
    from plenum.ops import quality_learn

    x.add_argument(
        "--learn",
        choices=quality_learn.METHODS,
        help="in place of a condition, a check that learns what is usual for each point: "
        "unusual (far from that time of day in its last two weeks), pattern (far from that "
        "time of the week), shift (two days at a new level)",
    )
    x.add_argument(
        "--level", choices=quality_learn.LEVELS, help="how readily --learn flags (normal)"
    )
    x.add_argument(
        "--least",
        type=float,
        help="with --learn: how far outside the usual range a reading must be to be a "
        "finding, from the range's nearest edge, in the point's own unit",
    )


def _more_ways(x: argparse.ArgumentParser) -> None:
    """What the similar and file ways to fill take (0.35.0)."""
    x.add_argument("--other", help="the similar way: the other point's id")
    x.add_argument("--file", help="the file way: a file with a time and a value on each line")
    x.add_argument(
        "--tz",
        help="the time zone of the file's times when they do not say (an IANA name, "
        "such as America/Chicago)",
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="plenum", description=__doc__)
    p.add_argument("--version", action="version", version=f"plenum {__version__}")
    p.add_argument("--database-url", help="overrides PLENUM_DATABASE_URL")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="apply pending migrations").set_defaults(func=cmd_migrate)

    s = sub.add_parser(
        "brick-load",
        help="load Brick's classes from --file or the packaged copy; with neither, work out "
        "again what Plenum takes from the Brick already loaded, with no file to hand",
    )
    w = s.add_mutually_exclusive_group()
    w.add_argument(
        "--file",
        help="a Brick.ttl from Brick's releases page (github.com/BrickSchema/Brick/releases), "
        "when the published release is newer than the packaged copy",
    )
    w.add_argument(
        "--packaged",
        action="store_true",
        help="load the copy packaged with the 'brick' extra, in place of the Brick loaded",
    )
    s.set_defaults(func=cmd_brick_load)

    s = sub.add_parser(
        "brick-upgrade",
        help="the Brick in use; check a newer release against the model (--file), then load "
        "it (--commit)",
    )
    s.add_argument(
        "--file",
        help="a Brick.ttl from Brick's releases page: checked against the model, not loaded",
    )
    s.add_argument(
        "--commit",
        action="store_true",
        help="load the release that was checked last (with --file: check it, then load it)",
    )
    s.add_argument("--discard", action="store_true", help="drop the release checked and not loaded")
    s.add_argument("--by", help="who is doing this (default: cli:<your login>)")
    s.set_defaults(func=cmd_brick_upgrade)

    s = sub.add_parser("load-locations", help="load locations from a CSV")
    s.add_argument("file")
    s.add_argument("--source", default="csv", help="source_system code (default: csv)")
    s.add_argument("--mapping", help="TOML mapping for a vendor export (see examples/mappings/)")
    s.add_argument("--dry-run", action="store_true", help="report the diff; write nothing")
    s.add_argument("--under", help="load into this one location (id, external id or name)")
    s.set_defaults(func=cmd_load_locations)

    s = sub.add_parser(
        "load-attributes", help="add attributes to existing entities from a CSV (enrichment)"
    )
    s.add_argument("file")
    s.add_argument("--mapping", required=True, help="TOML enrichment mapping")
    s.add_argument("--dry-run", action="store_true", help="report the matches; write nothing")
    s.set_defaults(func=cmd_load_attributes)

    s = sub.add_parser("export-brick", help="write the model as a Brick Turtle file")
    s.add_argument("out")
    s.add_argument("--base", default="urn:plenum:", help="IRI base for entities")
    s.add_argument(
        "--s223",
        action="store_true",
        help="say it in ASHRAE 223 as well, on the same things: one file, both standards",
    )
    s.set_defaults(func=cmd_export_brick)

    s = sub.add_parser(
        "s223",
        help="ASHRAE 223 beside Brick: the release in use, loading another, which 223 class "
        "each Brick class is written as, the mediums, the check of a building, the export",
    )
    xs = s.add_subparsers(dest="action", required=True)
    xs.add_parser("release", help="the 223 release in use")
    c = xs.add_parser(
        "load",
        help="read another 223 release file and say what it changes; --commit loads it",
    )
    c.add_argument("--file", help="223p.ttl from data.ashrae.org; omit for the packaged copy")
    c.add_argument("--commit", action="store_true")
    c = xs.add_parser("crosswalk", help="each Brick class in use and its 223 class")
    c.add_argument("q", nargs="?", help="filter by name")
    c = xs.add_parser("set-class", help="say which 223 class a Brick class is written as")
    c.add_argument("brick_class")
    c.add_argument("s223_class", nargs="?", help="omit for: this class has no 223 class here")
    c.add_argument("--clear", action="store_true", help="back to what Plenum ships")
    c.add_argument("--note")
    c.add_argument("--dry-run", action="store_true")
    c = xs.add_parser("mediums", help="what can flow along a feeds link")
    c.add_argument("q", nargs="?", help="filter by name")
    c = xs.add_parser("check", help="check one building against 223's rules")
    c.add_argument("building")
    c.add_argument("--no-keep", action="store_true", help="do not replace the last kept check")
    c = xs.add_parser("export", help="write the model, or one building, as 223 Turtle")
    c.add_argument("out")
    c.add_argument("--building")
    c.add_argument("--base", default="urn:plenum:", help="IRI base for entities")
    c.add_argument(
        "--as-read",
        action="store_true",
        help="write things that came from a 223 file under the IRIs they had there",
    )
    c = xs.add_parser(
        "import",
        help="read a 223 model file into one building and say what it makes; --commit reads it in",
    )
    c.add_argument("building")
    c.add_argument("file", nargs="?", help="the project's 223 model (Turtle)")
    c.add_argument(
        "--sample",
        action="store_true",
        help="read the file that comes with Plenum: the air system of the `plenum demo` building",
    )
    c.add_argument("--check", action="store_true", help="also check the file against 223's rules")
    c.add_argument("--commit", action="store_true")
    c = xs.add_parser("imports", help="the 223 files read in")
    c.add_argument("--building")
    c = xs.add_parser("remove-import", help="take one 223 import out again; --commit does it")
    c.add_argument("id", help="from `plenum s223 imports`")
    c.add_argument("--commit", action="store_true")
    c = xs.add_parser("connections", help="an equipment's inlets and outlets, and what joins them")
    c.add_argument("equipment")
    s.set_defaults(func=cmd_s223)

    s = sub.add_parser("validate-brick", help="SHACL-validate the model, or a Turtle export")
    s.add_argument("file", nargs="?", help="a Turtle file; omit to validate the database")
    s.add_argument("--base", default="urn:plenum:", help="IRI base used at export")
    s.set_defaults(func=cmd_validate_brick)

    s = sub.add_parser(
        "too-general",
        help="points whose Brick class says less than their names do (a valve on its box)",
    )
    s.add_argument("--building", help="one building (id or name); default every building")
    s.set_defaults(func=cmd_too_general)

    s = sub.add_parser(
        "setpoints",
        help="which sensor each setpoint is for: list the setpoints that need a link, "
        "list the links made, link one, or unlink one",
    )
    s.add_argument("action", choices=["list", "links", "link", "unlink"])
    s.add_argument("setpoint", nargs="?", help="link/unlink: the setpoint (model point id or name)")
    s.add_argument("--sensor", help="link: the sensor it is the target for")
    s.add_argument(
        "--building", help="list, links: one building (id or name); default every building"
    )
    s.add_argument("--by", default=None, help="who is making the change")
    s.add_argument("--commit", action="store_true", help="make the change; default a dry run")
    s.set_defaults(func=cmd_setpoints)

    s = sub.add_parser(
        "deviations",
        help="approved deviations from Brick: list them, approve a finding of validate-brick, "
        "or revoke one",
    )
    s.add_argument("action", nargs="?", choices=["list", "approve", "revoke"], default="list")
    s.add_argument("subject", nargs="?", help="approve: the entity Brick named; revoke: the id")
    s.add_argument("path", nargs="?", help="approve: the link, e.g. feeds")
    s.add_argument("object", nargs="?", help="approve: the entity at the other end")
    s.add_argument("--reason", help="approve: why the model is right and stays as built")
    s.add_argument("--by", help="who approves or revokes")
    s.add_argument("--revoked", action="store_true", help="list: the revoked ones too")
    s.add_argument("--dry-run", action="store_true", help="say what would be done; write nothing")
    s.set_defaults(func=cmd_deviations)

    sub.add_parser("status", help="entity counts by Brick class").set_defaults(func=cmd_status)

    s = sub.add_parser(
        "diagnostics",
        help="how the install is keeping up: machines, stores, jobs, warnings",
        description="The Diagnostics page's figures and warnings. Exits 1 when there "
        "is a warning, so a script can watch it.",
    )
    s.add_argument("--long", action="store_true", help="the long-term view's page times (30 days)")
    s.set_defaults(func=cmd_diagnostics, action="show")
    ds = s.add_subparsers(dest="action")
    ds.add_parser("show", help="the figures and the warnings (the default)")
    ds.add_parser("collect", help="take this minute's figures now (plenum-web does this itself)")
    x = ds.add_parser("line", help="move a warning line: plenum diagnostics line disk 85")
    x.add_argument("key", help="disk | mem | cpu | stale_min | fresh_min | connections")
    x.add_argument("value", help="the number, or `default` for Plenum's own")
    x = ds.add_parser("alerts", help="where warnings are sent, and the last ones sent")
    x.add_argument("--test", action="store_true", help="send a test to each place now")

    s = sub.add_parser(
        "activity",
        help="who changed what, and when, newest first",
        description="The Activity page from a shell: each change with who made it and how "
        "(the web app, the agent, an AI assistant, the command line).",
    )
    s.add_argument("--who", help="one person's changes")
    s.add_argument(
        "--area", help='one kind of thing: "Equipment", "Points", "Devices", "Users" ...'
    )
    s.add_argument("--find", help="part of a name")
    s.add_argument("--limit", type=int, default=activity_ops.PAGE)
    s.add_argument("--before", help="the `Older:` value printed at the foot of the page before")
    s.set_defaults(func=cmd_activity)

    s = sub.add_parser("wiki", help="a building's wiki page: conventions, history, quirks")
    ws = s.add_subparsers(dest="action", required=True)
    x = ws.add_parser("list", help="the buildings that have a page")
    x.add_argument("--all", action="store_true", help="every building, with or without a page")
    x = ws.add_parser("show", help="print a building's page (Markdown)")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--revision", type=int, help="the page as it was saved then")
    x = ws.add_parser("set", help="make a file the building's page; an empty file takes it down")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("file", help="a Markdown file, or - for standard input")
    x.add_argument("--note", help="why, kept with the revision")
    x.add_argument("--commit", action="store_true", help="save; the default is a dry run")
    s.set_defaults(func=cmd_wiki)

    s = sub.add_parser(
        "publish",
        help="publish the model to the data foundation, a person's act; and point data, "
        "which a person starts and a timer keeps flowing",
    )
    ps = s.add_subparsers(dest="action", required=True)
    x = ps.add_parser("status", help="what is published, and what changed since")
    x.add_argument("--all", action="store_true", help="list never-published buildings too")
    x = ps.add_parser(
        "buildings",
        help="publish every building's own record at once (one building's goes with its spatial)",
    )
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser("changed", help="publish again every area published before and changed since")
    x.add_argument(
        "--first",
        action="store_true",
        help="also every area that holds something and has never been published",
    )
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser("spatial", help="publish one building's floors and rooms")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser("mechanical", help="publish one building's equipment, zones and loops")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser("utilities", help="publish one building's meters and what they measure")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser("wiki", help="publish one building's wiki page")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser(
        "start",
        help="start a building's point data: publish its points and keep its samples flowing",
    )
    x.add_argument("building", nargs="?", help="the building: name, code or id")
    x.add_argument(
        "--all",
        action="store_true",
        help="every building with bound points that is not streaming (hidden ones left out)",
    )
    x.add_argument("--commit", action="store_true", help="start; the default is a dry run")
    x = ps.add_parser("stop", help="stop a building's point data; what is in the store stays")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="stop; the default is a dry run")
    x = ps.add_parser(
        "points",
        help="publish a change to the points of a building whose point data was started",
    )
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="publish; the default is a dry run")
    x = ps.add_parser(
        "stream",
        help="send the waiting samples of every streaming building (run by a timer, "
        "every few minutes)",
    )
    x.add_argument(
        "--seconds", type=float, default=240.0, help="about how long one run works (default 240)"
    )
    x.add_argument(
        "--quality-seconds",
        type=float,
        default=60.0,
        help="at most about how long the virtual points, and then the data quality checks, "
        "work afterwards (default 60)",
    )
    x.add_argument(
        "--total-seconds",
        type=float,
        default=270.0,
        help="the whole run, send, virtual points and checks, ends by about then, so the "
        "next run of a five-minute timer starts on time; what the send leaves is shared by "
        "the virtual points and the checks (default 270)",
    )
    x.add_argument(
        "--no-quality", action="store_true", help="send only; do not run the checks afterwards"
    )
    x = ps.add_parser("store", help="where to publish (the password is asked, not typed)")
    x.add_argument("--host", required=True)
    x.add_argument("--username", required=True)
    x.add_argument("--port", type=int, default=publish_ops.DEFAULT_PORT)
    x.add_argument("--database", default=publish_ops.DEFAULT_DATABASE)
    x.add_argument("--secure", action="store_true", help="connect over https")
    ps.add_parser("test", help="can Plenum publish with the saved settings")
    s.set_defaults(func=cmd_publish)

    s = sub.add_parser(
        "history",
        help="history import: a building's past samples, from a landing table in the "
        "data foundation into point data (docs/publish.md)",
    )
    hs = s.add_subparsers(dest="action", required=True)
    x = hs.add_parser(
        "status", help="what waits in the landing table, by month, and what was copied"
    )
    x.add_argument("building", nargs="?", help="a building: name, code or id (else every one)")
    hs.add_parser("template", help="print an example of the file `history load` takes")
    x = hs.add_parser(
        "load", help="send a CSV file of past samples (source_id, ts, value, unit) to landing"
    )
    x.add_argument("file", help="the file, on this host")
    x.add_argument("--commit", action="store_true", help="send; the default reads and counts")
    x = hs.add_parser(
        "copy", help="copy a building's waiting months from the landing table into point data"
    )
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--month", help="only this month, as 2025-03")
    x.add_argument(
        "--again",
        action="store_true",
        help="every month that has rows, copied before or not (after a historian id was put right)",
    )
    x.add_argument("--commit", action="store_true", help="copy; the default is a dry run")
    x = hs.add_parser(
        "clear", help="delete a building's landing rows once every month of them is copied"
    )
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--commit", action="store_true", help="delete; the default is a dry run")
    x = hs.add_parser(
        "start", help="take a point's history only from a date on (its id meant something else)"
    )
    x.add_argument("point", help="the point: id, or name where it is the only one")
    x.add_argument("since", help="a UTC date or time (2024-06-01), or `first` to take all of it")
    x.add_argument("--commit", action="store_true", help="save; the default is a dry run")
    x = hs.add_parser(
        "remove", help="take a point's imported samples out again (it was matched to a wrong id)"
    )
    x.add_argument("point", help="the point: id, or name where it is the only one")
    x.add_argument("--commit", action="store_true", help="delete; the default counts")
    s.set_defaults(func=cmd_history)

    s = sub.add_parser(
        "sync",
        help="sync sources: systems that send Plenum their points and samples with their "
        "own times (docs/data-integration.md)",
    )
    ys = s.add_subparsers(dest="action", required=True)
    ys.add_parser("list", help="the sync sources, and what each last said and sent")
    x = ys.add_parser(
        "points",
        help="a source's points as a tree: its sites; with --site that site's equipment; "
        "with --equip too, the points. --bound lists the points in the model",
    )
    x.add_argument("code", help="the sync source")
    x.add_argument("--site", help="a site, by its name")
    x.add_argument("--equip", help='an equipment of that site ("" for points on none)')
    x.add_argument("--find", help="only points whose name, id or equipment contains this")
    x.add_argument("--unbound", action="store_true", help="only points not yet in the model")
    x.add_argument("--bound", action="store_true", help="the points in the model, in one list")
    x = ys.add_parser("add", help="add a sync source; prints its token once")
    x.add_argument("code", help="a short name: lowercase letters, digits and dashes")
    x.add_argument("--label", help="what people call it")
    x.add_argument("--commit", action="store_true", help="add it; the default is a dry run")
    x = ys.add_parser(
        "set",
        help="say which one project at the source system the sync source is for; "
        "a sender in any other is then refused",
    )
    x.add_argument("code", help="the sync source")
    x.add_argument("--project", default="", help='the project\'s name there, exactly ("" for any)')
    x.add_argument("--commit", action="store_true", help="set it; the default is a dry run")
    x = ys.add_parser(
        "learn", help="ask a sync source for its point list; its sender sends it at its next call"
    )
    x.add_argument("code", help="the sync source")
    x.add_argument("--commit", action="store_true", help="ask; the default is a dry run")
    x = ys.add_parser(
        "past",
        help="a source's past data: where it stands; with --ask, ask the source for it (its "
        "sender picks the request up, sends a month at a time, and Plenum copies each month "
        "to the points)",
    )
    x.add_argument("code", help="the sync source")
    x.add_argument("--ask", action="store_true", help="ask for past data")
    x.add_argument("--site", help="only this site, by its name (default: every site with points)")
    x.add_argument("--since", help="the first month wanted, as 2024-01 (default: two years back)")
    x.add_argument(
        "--again", action="store_true", help="send again what was sent for a point before"
    )
    x.add_argument("--cancel", metavar="ID", help="stop a request, by its id")
    x.add_argument("--retry", metavar="ID", help="take up a request that stopped on an error")
    x.add_argument("--months", action="store_true", help="list each request's months")
    x.add_argument("--all", action="store_true", help="list sites with no points ready too")
    x.add_argument(
        "--work",
        action="store_true",
        help="copy the months that have been sent, now (the web app does this by itself)",
    )
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = ys.add_parser("token", help="a new token for a sync source; the earlier one stops working")
    x.add_argument("code", help="the sync source")
    x.add_argument("--commit", action="store_true", help="renew; the default is a dry run")
    s.set_defaults(func=cmd_sync)

    s = sub.add_parser(
        "mqtt",
        help="MQTT sources: brokers Plenum listens to, and the listener itself "
        "(docs/data-integration.md)",
    )
    ym = s.add_subparsers(dest="action", required=True)
    ym.add_parser("list", help="the MQTT sources, and what the listener last saw of each")
    ym.add_parser("presets", help="the layouts a source's messages can be read by")
    x = ym.add_parser(
        "run", help="the listener: connect to every source's broker and keep its samples"
    )
    x.add_argument("--every", type=float, default=5.0, help="seconds between writes (default 5)")
    x = ym.add_parser(
        "check",
        help="try a source's broker, login, topics and layout: listen a while, show what "
        "came, write nothing",
    )
    x.add_argument("code", help="the MQTT source")
    x.add_argument("--seconds", type=float, default=20.0, help="how long to listen (default 20)")
    x.add_argument("--show", type=int, default=20, help="devices to show (default 20)")

    def _mqtt_fields(x: argparse.ArgumentParser, adding: bool) -> None:
        x.add_argument("--label", help="what people call it")
        x.add_argument("--port", type=int, help="default 8883 with TLS, 1883 without")
        x.add_argument("--tls", choices=("on", "off"), help="encrypt the connection (default on)")
        x.add_argument("--ca-file", help="for a broker with a private certificate: its CA file")
        x.add_argument("--credential", help="the broker login's name in the credential store")
        x.add_argument("--client-id", help="the name Plenum connects under (default: made)")
        x.add_argument("--topic", action="append", help="a topic to listen to; may repeat")
        x.add_argument(
            "--layout",
            help="how messages are read: a preset (plenum mqtt presets) or a JSON object"
            + (" (default lorawan-uplink)" if adding else ""),
        )
        x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")

    x = ym.add_parser("add", help="add an MQTT source")
    x.add_argument("code", help="a short name: lowercase letters, digits and dashes")
    x.add_argument("host", help="the broker's name or address")
    _mqtt_fields(x, True)
    x = ym.add_parser("set", help="change an MQTT source; only what is given changes")
    x.add_argument("code", help="the MQTT source")
    x.add_argument("--host", help="the broker's name or address")
    x.add_argument("--discover", choices=("on", "off"), help="list values not seen before")
    x.add_argument("--enabled", choices=("on", "off"), help="off: disconnect from its broker")
    _mqtt_fields(x, False)
    s.set_defaults(func=cmd_mqtt)

    s = sub.add_parser(
        "haystack",
        help="Haystack sources: servers Plenum signs in to and reads stored history from, "
        "and the reader itself (docs/data-integration.md)",
    )
    yh = s.add_subparsers(dest="action", required=True)
    yh.add_parser("list", help="the Haystack sources, and what the reader last saw of each")
    x = yh.add_parser(
        "run", help="the reader: sign in to every source and read its bound points' history"
    )
    x.add_argument(
        "--every", type=float, default=5.0, help="seconds between looks at the setup (default 5)"
    )
    x = yh.add_parser(
        "check",
        help="try a source's address and login: sign in, read three points and a day of "
        "history, write nothing",
    )
    x.add_argument("code", help="the Haystack source")
    x = yh.add_parser("learn", help="ask a source for its point list (one read of its filter)")
    x.add_argument("code", help="the Haystack source")
    x.add_argument("--commit", action="store_true", help="ask; the default is a dry run")

    def _haystack_fields(x: argparse.ArgumentParser) -> None:
        x.add_argument("--label", help="what people call it")
        x.add_argument("--credential", help="the server login's name in the credential store")
        x.add_argument(
            "--sign-in",
            choices=("auto", "haystack", "station", "basic"),
            help="how the server signs in (default auto: ask the server)",
        )
        x.add_argument("--ca-file", help="for a server with a private certificate: its CA file")
        x.add_argument("--filter", help="which records Learn lists (default 'point and his')")
        x.add_argument(
            "--group-tag",
            help="the tags that say where a point is, outermost first, separated by commas "
            "(default siteRef: site, building and floor, as far as the server tags them)",
        )
        x.add_argument("--every", type=int, help="seconds between rounds (default 900)")
        x.add_argument("--pause", type=int, help="milliseconds between requests (default 250)")
        x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")

    x = yh.add_parser("add", help="add a Haystack source")
    x.add_argument("code", help="a short name: lowercase letters, digits and dashes")
    x.add_argument("uri", help="where its Haystack service is, such as https://host/haystack")
    _haystack_fields(x)
    x = yh.add_parser("set", help="change a Haystack source; only what is given changes")
    x.add_argument("code", help="the Haystack source")
    x.add_argument("--uri", help="where its Haystack service is")
    x.add_argument("--enabled", choices=("on", "off"), help="off: stop reading its server")
    _haystack_fields(x)
    s.set_defaults(func=cmd_haystack)

    s = sub.add_parser(
        "broker",
        help="Plenum's own MQTT broker: switch it on, give devices logins, see who is connected",
    )
    yb = s.add_subparsers(dest="action", required=True)
    yb.add_parser("show", help="the broker, whether it is running, its logins and who is connected")
    for name, about in (
        ("on", "switch the broker on: Plenum starts it within seconds"),
        ("off", "switch the broker off: Plenum stops it"),
        ("set", "change where devices connect; only what is given changes"),
    ):
        x = yb.add_parser(name, help=about)
        x.add_argument("--port", type=int, help="the port devices connect to (default 1883)")
        x.add_argument("--local-port", type=int, help="the loopback port Plenum reads it on (1884)")
        x.add_argument(
            "--cert-file", help="a certificate file on this host: devices connect encrypted"
        )
        x.add_argument("--key-file", help="the certificate's key file")
        x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = yb.add_parser("add-login", help="a login for a device; its password is shown once")
    x.add_argument("name", help="lowercase letters, digits, _ . -")
    x.add_argument(
        "--topic",
        action="append",
        help="a topic it may publish to; may repeat (default devices/NAME/#)",
    )
    x.add_argument("--note", help="what it is, for people")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = yb.add_parser("set-login", help="change a login; only what is given changes")
    x.add_argument("name")
    x.add_argument("--topic", action="append", help="a topic it may publish to; may repeat")
    x.add_argument("--enabled", choices=("on", "off"), help="off: the broker turns it away")
    x.add_argument("--note", help="what it is, for people")
    x.add_argument("--new-password", action="store_true", help="make a new password, shown once")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = yb.add_parser("remove-login", help="take a login away")
    x.add_argument("name")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = yb.add_parser("listen", help="add an MQTT source that listens to Plenum's broker")
    x.add_argument("code", help="a short name: lowercase letters, digits and dashes")
    x.add_argument("--label", help="what people call it")
    x.add_argument("--topic", action="append", help="a topic to listen to; may repeat (default #)")
    x.add_argument(
        "--layout", help="how messages are read: a preset or a JSON object (default json)"
    )
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = yb.add_parser("run", help="run the broker from this process instead of the web app")
    x.add_argument("--every", type=float, default=5.0, help="seconds between looks (default 5)")
    s.set_defaults(func=cmd_broker)

    s = sub.add_parser(
        "sampling",
        help="sampling rules: which of a point's samples are kept in the data foundation",
    )
    ss = s.add_subparsers(dest="action", required=True)
    ss.add_parser("list", help="the rules in force, and how many points each decides for")
    x = ss.add_parser(
        "set", help="set a group's rule; neither --every nor --on-change is every sample"
    )
    x.add_argument(
        "group",
        help="a kind of value (number, bool, enum, string), a Brick class, or all for any "
        "other point",
    )
    x.add_argument("--every", type=int, metavar="MINUTES", help="one sample every so many minutes")
    x.add_argument("--on-change", action="store_true", help="one when the value changes")
    x.add_argument(
        "--heartbeat",
        type=int,
        metavar="MINUTES",
        help="with --on-change: at least this often (60)",
    )
    x.add_argument("--commit", action="store_true", help="set it; the default is a dry run")
    x = ss.add_parser("remove", help="take a group's rule away (not the one for all)")
    x.add_argument("group")
    x.add_argument("--commit", action="store_true", help="remove it; the default is a dry run")
    s.set_defaults(func=cmd_sampling)

    s = sub.add_parser(
        "quality",
        help="data quality: what the checks found in the samples, and device health",
    )
    qs = s.add_subparsers(dest="action", required=True)
    qs.add_parser(
        "buildings",
        help="every building with how much is waiting for a person in it, the worst first",
    )
    x = qs.add_parser("list", help="a building's findings, by device (the last 7 days)")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("--kind", choices=quality_ops.KINDS, help="one check only")
    x.add_argument("--state", choices=["now", "over"], help="still going on, or over")
    x.add_argument("--since", help="from this time on (UTC), such as 2026-03-01")
    x.add_argument(
        "--area", choices=quality_ops.AREAS, help="a meter's points (utility) or the rest"
    )
    x.add_argument("--limit", type=int, default=500, help="list at most this many (500)")
    x.add_argument(
        "--outcome",
        choices=quality_ops._SHOWN,
        help="which findings: todo (the default: undecided, and to be fixed at the source "
        "and still going on), open (undecided), source, fill, exclude, dismiss, cleaned "
        "(filled or excluded), auto (cleaned by Plenum itself), or all",
    )
    x.add_argument("--ids", action="store_true", help="give each finding's id, for decide")
    x = qs.add_parser(
        "decide",
        help="say what happens to findings: fix at the source, exclude, or not a problem",
    )
    x.add_argument("outcome", choices=[*quality_ops.DECIDABLE, "open"], help="open: take it back")
    x.add_argument("ids", nargs="+", help="the findings' ids (quality list --ids)")
    x.add_argument("--note", help="why, for whoever reads it later")
    x.add_argument(
        "--again",
        action="store_true",
        help="with dismiss: turn this check off for the point, so it is not raised again",
    )
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser("preview", help="what each way to fill would put in a finding's range")
    x.add_argument("id", help="the finding's id (quality list --ids)")
    x.add_argument("--value", type=float, help="the manual method's value")
    x.add_argument(
        "--similar",
        action="store_true",
        help="list the other points of the same equipment by how closely each moves with "
        "this one, and work the similar way out from the closest",
    )
    _more_ways(x)
    x = qs.add_parser(
        "fill", help="fill a finding's range in the store with estimated samples; can be undone"
    )
    x.add_argument("id", help="the finding's id (quality list --ids)")
    x.add_argument("method", choices=quality_fix_ops.METHODS, help="see them with quality preview")
    x.add_argument("--value", type=float, help="the manual method's value")
    _more_ways(x)
    x.add_argument("--note", help="why, for whoever reads it later")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser(
        "fill-all",
        help="fill many findings at once, each by Plenum's suggestion: a whole outage; "
        "critical points and findings with no suggestion are left",
    )
    x.add_argument("building", nargs="?", help="the building: name, code or id")
    x.add_argument("--since", help="findings that began from here (UTC), such as 2026-03-01T08:50")
    x.add_argument("--until", help="and up to here")
    x.add_argument("--kind", choices=quality_ops.KINDS, help="one check only (an outage: missing)")
    x.add_argument("--ids", nargs="+", help="or: the findings' ids (quality list --ids)")
    x.add_argument(
        "--include-critical",
        action="store_true",
        help="fill the findings on critical points too (left for a person by default)",
    )
    x.add_argument("--note", help="why, for whoever reads it later")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser("undo", help="undo a fill or an exclusion: the measured samples go back")
    x.add_argument("id", help="the correction's id (quality history), a finding's, or a batch's")
    x.add_argument("--finding", action="store_true", help="the id is a finding's")
    x.add_argument(
        "--batch", action="store_true", help="the id is a batch's: everything filled together"
    )
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser("history", help="every fill and exclusion made in a building")
    x.add_argument("building", help="the building: name, code or id")
    x = qs.add_parser("checks", help="the saved custom checks")
    x = qs.add_parser(
        "custom",
        help="save a custom check: a condition, true of a bad sample, for a group of points",
    )
    x.add_argument("name", help="the check's name; an existing name changes that check")
    x.add_argument(
        "group", nargs="?", help="a kind of value (number, bool), a Brick point class, point:<id>"
    )
    x.add_argument(
        "condition", nargs="?", help="a formula, such as 'value > 85' (plenum help quality)"
    )
    x.add_argument("--minutes", type=float, help="the condition must hold this long")
    x.add_argument("--unit", help="only the group's points in this unit")
    x.add_argument("--tz", help=_TZ_HELP)
    _learn(x)
    x.add_argument("--off", action="store_true", help="keep the check and stop it finding")
    x.add_argument("--remove", action="store_true", help="take the check away")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser("look", help="where a condition held over a range, once: nothing is saved")
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("group", help="a kind of value (number, bool), a Brick point class, point:<id>")
    x.add_argument("condition", help="a formula, such as 'value > 85' ('' with --learn)")
    x.add_argument("start", help="from this time (UTC), such as 2026-03-01")
    x.add_argument("end", help="to this time (UTC); at most 31 days")
    x.add_argument("--minutes", type=float, help="the condition must hold this long")
    x.add_argument("--unit", help="only the group's points in this unit")
    x.add_argument("--tz", help=_TZ_HELP)
    _learn(x)
    x = qs.add_parser("rules", help="the sensitivity rules in force, and the defaults")
    x = qs.add_parser("rule", help="set what a check takes for a finding, for a group of points")
    x.add_argument("check", choices=quality_rules_ops.CHECKS)
    x.add_argument(
        "group", help="a kind of value (number, bool), a Brick point class, or a point's id"
    )
    x.add_argument("--off", action="store_true", help="turn the check off for the group")
    x.add_argument("--low", type=float, help="range: a value below this is a finding")
    x.add_argument("--high", type=float, help="range: a value above this is a finding")
    x.add_argument("--size", type=float, help="spike: a jump of more than this, there and back")
    x.add_argument("--hours", type=float, help="flatline: the same value for this long")
    x.add_argument(
        "--zero-ok",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="flatline: a flat zero is equipment that is off, not a finding",
    )
    x.add_argument("--intervals", type=int, help="missing: this many missed in a row")
    x.add_argument("--unit", help="only the group's points in this unit")
    x.add_argument("--remove", action="store_true", help="take the group's rule away")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser(
        "critical",
        help="the critical points (never cleaned by Plenum itself); add or remove a line",
    )
    x.add_argument("--group", help="a Brick point class; the classes under it are covered")
    x.add_argument("--on", help="the class of what the point is on: AHU, Meter, Chiller")
    x.add_argument("--point", help="one point, by its id")
    x.add_argument("--not-critical", action="store_true", help="with --point: it is not critical")
    x.add_argument("--remove", action="store_true", help="take the line away")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser(
        "auto", help="automatic cleaning: the switches and limits; give one to change it"
    )
    for name, what in (
        ("on", "the master switch"),
        ("missing", "clean short gaps"),
        ("spike", "clean spikes"),
        ("range", "clean out-of-range readings"),
        ("counter", "clean counter faults"),
    ):
        x.add_argument(f"--{name}", action=argparse.BooleanOptionalAction, default=None, help=what)
    x.add_argument("--established-days", type=int, help="days before a point is established")
    x.add_argument("--long-days", type=int, help="days before the longer limit applies")
    x.add_argument("--short-minutes", type=int, help="longest finding cleaned, established")
    x.add_argument("--long-minutes", type=int, help="longest finding cleaned, after long-days")
    x.add_argument("--per-day", type=int, help="most findings cleaned on one point in a day")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser("health", help="each device's delivery and data over the last 7 days")
    x.add_argument("building", nargs="?", help="one building; all when left out")
    x = qs.add_parser(
        "check",
        help="put an older range through the checks (by itself Plenum looks back 30 days)",
    )
    x.add_argument("building", help="the building: name, code or id")
    x.add_argument("start", help="from this time (UTC), such as 2026-03-01")
    x.add_argument("end", help="to this time (UTC)")
    x.add_argument("--point", help="one point only: its id")
    x.add_argument("--commit", action="store_true", help="do it; the default is a dry run")
    x = qs.add_parser(
        "run", help="put the new samples through the checks (plenum publish stream does this)"
    )
    x.add_argument("--seconds", type=float, default=120.0)
    s.set_defaults(func=cmd_quality)

    s = sub.add_parser("completeness", help="gap / population per check, blocking first")
    s.add_argument("site", nargs="?", help="site name or external id; omit for every site")
    s.add_argument("--stage", help="only this stage's checks")
    s.add_argument("--blocking", action="store_true", help="only blocking checks")
    s.set_defaults(func=cmd_completeness)

    s = sub.add_parser("tree", help="the location tree with provenance")
    s.add_argument("root", nargs="?", help="a location name or external id; omit for all roots")
    s.add_argument("--depth", type=int, default=2)
    s.add_argument("--no-attributes", action="store_true")
    s.set_defaults(func=cmd_tree)

    s = sub.add_parser("inspect", help="sniff a CSV export: header, columns, presets that fit")
    s.add_argument("file")
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("propose-mapping", help="propose column roles and room-type meanings")
    s.add_argument("file")
    s.add_argument("--scope", required=True, help="a draft name the proposals live under")
    s.add_argument("--source", default="csv", help="source_system code for the mapping")
    s.set_defaults(func=cmd_propose_mapping)

    s = sub.add_parser("proposals", help="review groups in a scope")
    s.add_argument("scope")
    s.add_argument("--status", default="pending")
    s.add_argument("--kind")
    s.set_defaults(func=cmd_proposals)

    s = sub.add_parser("decide", help="accept | correct | reject a group or ids")
    s.add_argument("decision", choices=["accept", "correct", "reject"])
    s.add_argument("--group", help="group_key from `proposals`")
    s.add_argument("--ids", type=int, nargs="*", help="proposal ids instead of a group")
    s.add_argument("--value", help='JSON for correct, e.g. \'{"role": "room_name"}\'')
    s.add_argument("--scope")
    s.add_argument("--by")
    s.add_argument("--note")
    s.set_defaults(func=cmd_decide)

    s = sub.add_parser("edit", help="rename | move | create | remove | restore | link a location")
    es = s.add_subparsers(dest="action", required=True)
    e = es.add_parser("rename", help="change the display name (the source id is untouched)")
    e.add_argument("target", help="an id, a source external id or an exact name")
    e.add_argument("name")
    e = es.add_parser("move", help="reparent a location and its subtree")
    e.add_argument("target")
    e.add_argument("parent", nargs="?", help="the new parent; omit with --root")
    e.add_argument("--root", action="store_true", help="make it a root (site level)")
    e = es.add_parser("create", help="a location no source has")
    e.add_argument("name")
    e.add_argument("--class", dest="brick_class", default="rec:Site")
    e.add_argument("--parent")
    e.add_argument("--space-type")
    e = es.add_parser("remove", help="take a location and its subtree out of the tree")
    e.add_argument("target")
    e = es.add_parser("restore", help="bring a removed location back")
    e.add_argument("target")
    e = es.add_parser("link", help="attach a source identifier: this building is archibus 1001")
    e.add_argument("target")
    e.add_argument("source")
    e.add_argument("external_id")
    e = es.add_parser("unlink", help="detach a source identifier")
    e.add_argument("target")
    e.add_argument("source")
    e = es.add_parser("set", help="record a fact: set TARGET area 163005 --unit ft²")
    e.add_argument("target")
    e.add_argument("key")
    e.add_argument("value")
    e.add_argument("--unit")
    e = es.add_parser("clear", help="drop the operator's value for a key")
    e.add_argument("target")
    e.add_argument("key")
    e = es.add_parser("define", help="add a key to the owner's standard set")
    e.add_argument("key")
    e.add_argument("label")
    e.add_argument("--applies-to", nargs="+", required=True, help="class CURIEs, e.g. rec:Building")
    e.add_argument("--datatype", default="text", choices=["text", "number", "integer", "boolean"])
    e.add_argument("--unit")
    e = es.add_parser(
        "undefine",
        help="remove a fact the site defined by mistake (its values are kept as other facts)",
    )
    e.add_argument("key")
    e = es.add_parser("facts", help="every fact the site defined for itself, by class")
    e = es.add_parser("create-equipment", help="an equipment entity, placed in a location")
    e.add_argument("name")
    e.add_argument("--class", dest="brick_class", default="brick:Equipment")
    e.add_argument("--location", help="where it is (id, external id or exact name)")
    e.add_argument("--connection", help="the device that IS this equipment (links the connection)")
    e = es.add_parser("bind", help="drag one learned point onto an equipment or a location")
    e.add_argument("point", help="the learned point id (see: conn points)")
    e.add_argument("target", help="an equipment or a location")
    e.add_argument("--name", help="the model point's name; default: the device's name for it")
    e.add_argument("--class", dest="brick_class", default="brick:Point")
    e = es.add_parser("bind-connection", help="bind every unbound learned point of a device")
    e.add_argument("connection")
    e.add_argument("target", help="an equipment or a location")
    e.add_argument("--class", dest="brick_class", default="brick:Point")
    e = es.add_parser("unbind", help="take a point out of the model (the learned point stays)")
    e.add_argument("point", help="the model point's id or exact name")
    e = es.add_parser(
        "move-point",
        help="hand a point to another owner, or to a new part of its equipment (a valve)",
    )
    e.add_argument("point", help="the model point's id")
    e.add_argument("--to", help="an equipment, space, loop or system")
    e.add_argument("--part", help="name of a part of the point's equipment, made if missing")
    e.add_argument("--part-class", default="brick:Equipment", help="the new part's class")
    for e in es.choices.values():
        e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
        e.add_argument("--by")
        e.add_argument("--note")
    s.set_defaults(func=cmd_edit)

    s = sub.add_parser("build-mapping", help="assemble the mapping TOML from a scope's decisions")
    s.add_argument("scope")
    s.add_argument("--name", help="save under this name (omit for a dry run)")
    s.add_argument("--source", default="csv")
    s.add_argument("--file", help="the export, so skip_rows and encoding are detected")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_build_mapping)

    s = sub.add_parser("store-tables", help="the data foundation's tables, as Ask reads them")
    s.add_argument("tables", nargs="*", help="tables whose columns to describe in full")
    s.set_defaults(func=cmd_store_tables)
    s = sub.add_parser(
        "store-query",
        help="one read-only query on the data foundation, with Ask's limits (docs/ask.md)",
    )
    s.add_argument("sql", help='e.g. "SELECT building_name, count() FROM point GROUP BY 1"')
    s.set_defaults(func=cmd_store_query)

    s = sub.add_parser("trend", help="points over time, read from the data foundation")
    s.add_argument("points", nargs="+", help="model point ids (at most 24)")
    s.add_argument("--start", help="a time (ISO, UTC); 24 hours before the end when not given")
    s.add_argument("--end", help="a time (ISO, UTC); now when not given")
    s.add_argument(
        "--interval",
        default="auto",
        help="auto, samples (every sample), or seconds: 60, 300, 900, 3600, 86400",
    )
    s.add_argument("--time-zone", help="where a day starts (an IANA name); UTC when not given")
    s.set_defaults(func=cmd_trend)

    s = sub.add_parser(
        "virtual", help="virtual points: points worked out from other points by a formula"
    )
    vs = s.add_subparsers(dest="action", required=True)
    e = vs.add_parser("list", help="the virtual points of a building (or of every building)")
    e.add_argument("building", nargs="?", help="a building's id or name")
    e = vs.add_parser("check", help="check a formula without saving it")
    e.add_argument("owner", help="what the point would belong to: an equipment, meter or space")
    e.add_argument("formula", help='e.g. "[Meter A: Electric Power Sensor] + [Meter B: ...]"')
    e.add_argument("--step", type=int, help="seconds between values")
    e.add_argument("--missing", choices=MISSING_CHOICES, help=MISSING_HELP)
    e.add_argument("--class", dest="brick_class", help="for a new point: what it would be")
    e = vs.add_parser("set", help="make a virtual point, or change one (--point)")
    e.add_argument("--point", help="the virtual point to change; omit to make one")
    e.add_argument("--owner", help="what a new one belongs to")
    e.add_argument("--class", dest="brick_class", help="what it is: a Brick point class")
    e.add_argument("--name")
    e.add_argument("--unit", help='the unit of the result; "" for none')
    e.add_argument("--formula")
    e.add_argument("--step", type=int, help="seconds between values")
    e.add_argument("--missing", choices=MISSING_CHOICES, help=MISSING_HELP)
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = vs.add_parser(
        "missing",
        help="set what many virtual points do when an input has no reading "
        "(by default only usage and energy classes)",
    )
    e.add_argument("missing", choices=MISSING_CHOICES, help=MISSING_HELP)
    e.add_argument("building", nargs="?", help="one building; every building when not given")
    e.add_argument(
        "--all-classes",
        action="store_true",
        help="every virtual point, not only those under Energy Sensor or Usage Sensor",
    )
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = vs.add_parser("remove", help="take a virtual point out of the model")
    e.add_argument("point")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = vs.add_parser("detach", help="make a template's point an ordinary virtual point")
    e.add_argument("point")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = vs.add_parser("template", help="templates: one virtual point for every equipment of a kind")
    ts = e.add_subparsers(dest="template_action", required=True)
    ts.add_parser("list", help="every template, and how many points each has made")
    e = ts.add_parser("set", help="make a template, or change one (--template)")
    e.add_argument("--template", help="the template to change, by name or id; omit to make one")
    e.add_argument("--name", help="the template's own name")
    e.add_argument("--for", dest="for_class", help="the Brick equipment class it is for")
    e.add_argument("--class", dest="brick_class", help="the point it makes: a Brick point class")
    e.add_argument("--point-name", help="the made point's name; the class's when not given")
    e.add_argument("--unit", help='the unit of the result; "" for none')
    e.add_argument(
        "--formula", help='e.g. "[Return Air Temperature Sensor] - [Supply Air Temperature Sensor]"'
    )
    e.add_argument("--step", type=int, help="seconds between values; 0: from each point's inputs")
    e.add_argument("--missing", choices=MISSING_CHOICES, help=MISSING_HELP)
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = ts.add_parser("apply", help="make a template's point on the equipment it is for")
    e.add_argument("template", help="its name or id")
    e.add_argument("building", nargs="?", help="one building; every building when not given")
    e.add_argument("--only", nargs="+", help="ids of the equipment to make it on, when not all")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = ts.add_parser("remove", help="remove a template; its points stay unless --points")
    e.add_argument("template", help="its name or id")
    e.add_argument("--points", action="store_true", help="remove the points it made too")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = vs.add_parser("proposals", help="sums Plenum would make for meters marked virtual")
    e.add_argument("building", nargs="?")
    e = vs.add_parser("run", help="work the virtual points out now (the stream timer does this)")
    e.add_argument("--seconds", type=float, default=60.0)
    s.set_defaults(func=cmd_virtual)

    s = sub.add_parser(
        "points", help="data integration: every point of a building; a point's adjustment"
    )
    ps = s.add_subparsers(dest="action", required=True)
    e = ps.add_parser("list", help="the model points of a building (or of every building)")
    e.add_argument("building", nargs="?", help="a building's id or name")
    e.add_argument("--query", help="only points whose name, owner or device holds this")
    e.add_argument(
        "--no-unit",
        action="store_true",
        help="only number points with no unit (not those that have none by nature or were "
        "said to have none)",
    )
    e.add_argument(
        "--compact", action="store_true", help="each point's id, name, class and unit only"
    )
    e.add_argument("--limit", type=int, default=500)
    e = ps.add_parser("set", help="the same class, unit or Totalized mark for several points")
    e.add_argument("points", nargs="+", help="model point ids")
    e.add_argument("--class", dest="brick_class")
    e.add_argument("--unit", help="a label: it converts nothing (see: points adjust)")
    e.add_argument(
        "--has-no-unit",
        dest="no_unit",
        action="store_const",
        const=True,
        help="they rightly have no unit (a request count): not listed as missing one",
    )
    e.add_argument(
        "--ask-unit-again",
        dest="no_unit",
        action="store_const",
        const=False,
        help="take back --has-no-unit",
    )
    mark = e.add_mutually_exclusive_group()
    mark.add_argument(
        "--totalized",
        dest="totalized",
        action="store_const",
        const=True,
        help="they are running totals, like a meter's dial",
    )
    mark.add_argument(
        "--not-totalized",
        dest="totalized",
        action="store_const",
        const=False,
        help="they are not: each sample is an amount for its interval, or a plain measurement",
    )
    mark.add_argument(
        "--totalized-default",
        dest="totalized",
        action="store_const",
        const="default",
        help="take that back: their class and where they come from decide",
    )
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = ps.add_parser(
        "attention", help="what wants a person on a building's points, as Data integration lists it"
    )
    e.add_argument("building", nargs="?", help="a building's id or name; none is every building")
    e = ps.add_parser(
        "adjust", help="multiply, divide, add to or convert the number a point's device sends"
    )
    e.add_argument("point", help="the model point's id or exact name")
    e.add_argument("--multiply", type=float, help="1 takes it away")
    e.add_argument("--divide", type=float, help="1 takes it away")
    e.add_argument("--add", type=float, help="0 takes it away")
    e.add_argument(
        "--from", dest="convert_from", help='the unit the device sends; "" stops converting'
    )
    e.add_argument("--to", dest="convert_to", help="the unit to keep it in")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = ps.add_parser(
        "history", help="which adjustment a point's samples in the store were sent under"
    )
    e.add_argument("point", help="the model point's id or exact name")
    e = ps.add_parser(
        "correct", help="rewrite a point's earlier samples in the store to its present adjustment"
    )
    e.add_argument("point", help="the model point's id or exact name")
    e.add_argument("--since", help="a UTC time, e.g. 2026-11-01; the default is the first sample")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    e = ps.add_parser("undo-correction", help="take a points correct back")
    e.add_argument("id", help="the correction's id (points history)")
    e.add_argument("--commit", action="store_true", help="write; the default is a dry run")
    e.add_argument("--by")
    s.set_defaults(func=cmd_points)

    sub.add_parser("mappings", help="saved mappings and package presets").set_defaults(
        func=cmd_mappings
    )

    s = sub.add_parser("node", help="register | set | list acquisition nodes (VOLTTRON instances)")
    ns = s.add_subparsers(dest="action", required=True)
    n = ns.add_parser("register", help="one VOLTTRON instance whose historian writes here")
    n.add_argument("code", help="short lowercase name, e.g. node-1")
    n.add_argument("--label")
    n.add_argument("--host")
    n.add_argument("--dry-run", action="store_true")
    n = ns.add_parser("set", help="change a node's label or host")
    n.add_argument("code")
    n.add_argument("--label")
    n.add_argument("--host", help="ip/prefix the node's BACnet proxy binds, e.g. 10.0.0.5/24")
    n.add_argument("--dry-run", action="store_true")
    ns.add_parser("list", help="nodes with health")
    n = ns.add_parser("token", help="issue the node's token (shown once; revokes earlier ones)")
    n.add_argument("code")
    n.add_argument("--out", help="write it to this file (mode 600) instead of printing it")
    n.add_argument("--force", action="store_true", help="replace --out if it exists")
    n = ns.add_parser("revoke", help="revoke every token of a node")
    n.add_argument("code")
    n = ns.add_parser("tokens", help="tokens: prefix, issued, last used, revoked")
    n.add_argument("code", nargs="?")
    s.set_defaults(func=cmd_node)

    s = sub.add_parser("user", help="web sign-in accounts: add | list | set | password | logout")
    us = s.add_subparsers(dest="action", required=True)
    u = us.add_parser("add", help="a new account (the password is asked for)")
    u.add_argument("username")
    u.add_argument("--role", required=True, choices=["admin", "operator", "viewer"])
    u.add_argument("--name", help="display name")
    us.add_parser("list", help="accounts, roles, last sign-in")
    u = us.add_parser("set", help="change role, disable or enable (ends their sessions)")
    u.add_argument("username")
    u.add_argument("--role", choices=["admin", "operator", "viewer"])
    u.add_argument("--disable", action="store_true")
    u.add_argument("--enable", action="store_true")
    u.add_argument("--name", help="display name")
    u = us.add_parser("password", help="reset someone's password (ends their sessions)")
    u.add_argument("username")
    u = us.add_parser("logout", help="end every session of a user")
    u.add_argument("username")
    u = us.add_parser("events", help="sign-ins, failures, account changes")
    u.add_argument("username", nargs="?")
    u.add_argument("--limit", type=int, default=50)
    s.set_defaults(func=cmd_user)

    s = sub.add_parser(
        "secrets",
        help="the credential store: init | status | list | set | update | remove | events "
        "| rotate-key",
    )
    xs = s.add_subparsers(dest="action", required=True)
    xs.add_parser("init", help="create the master key file and register it (once per install)")
    xs.add_parser("status", help="is the master key present and the one the store uses")
    xs.add_parser("list", help="credentials, by name (never the secret)")
    x = xs.add_parser("set", help="create a credential or replace its secret (asked, not typed)")
    x.add_argument(
        "--source",
        default="distech-rest",
        help="the kind of data source it logs in to (default distech-rest); set once, on create",
    )
    x.add_argument("name", help="lowercase name, e.g. lakeside; referenced as secret://plenum/NAME")
    x.add_argument("--kind", default="login", choices=["login", "token", "certificate"])
    x.add_argument("--username")
    x.add_argument("--description")
    x.add_argument("--stdin", action="store_true", help="read the secret from stdin")
    x = xs.add_parser("update", help="change the username or description (not the secret)")
    x.add_argument("name")
    x.add_argument("--username")
    x.add_argument("--description")
    x = xs.add_parser("remove", help="delete a credential no connection uses")
    x.add_argument("name")
    x = xs.add_parser("events", help="the audit trail: sets, uses, fetches, denials")
    x.add_argument("--credential")
    x.add_argument("--node")
    x.add_argument("--limit", type=int, default=50)
    x = xs.add_parser("rotate-key", help="new master key; re-wraps every data key")
    x.add_argument("--out", help="with a systemd-sealed key: where to write the new key")
    s.set_defaults(func=cmd_secrets)

    s = sub.add_parser(
        "units",
        help="the units list: units [QUERY] | --unmapped | --map 'RAW=SYMBOL'",
    )
    s.add_argument("query", nargs="?", help="a few characters of a symbol, name or quantity")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument(
        "--unmapped", action="store_true", help="spellings sources use that have no unit"
    )
    s.add_argument(
        "--map", metavar="RAW=SYMBOL", help="teach Plenum a spelling, e.g. 'KW-total=kW'"
    )
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_units)

    s = sub.add_parser(
        "conn",
        help="connections: import | add | set | list | learn | points | tuning "
        "| export-config | maintain",
    )
    cs = s.add_subparsers(dest="action", required=True)
    c = cs.add_parser(
        "import",
        help="create connections from a device list CSV (Plenum format; a BACnet device table or "
        "a Haystack connector export is mapped automatically; --column for anything else)",
    )
    c.add_argument("node")
    c.add_argument("file")
    c.add_argument("--kind", default="bacnet", choices=["bacnet", "distech-rest"])
    c.add_argument(
        "--credential",
        action="append",
        metavar="GROUP=NAME",
        help="distech-rest: the credential a group's controllers use ('*=NAME' for the rest)",
    )
    c.add_argument("--prefix", required=True, help="device-path prefix, e.g. campus/building")
    c.add_argument("--tuning", help="tuning profile name; default: the kind's '1 min'")
    c.add_argument(
        "--router",
        action="append",
        metavar="NET=IP",
        help="the router that reaches a network, e.g. 1010=10.0.0.201 (repeatable)",
    )
    c.add_argument(
        "--column",
        action="append",
        metavar="FIELD=COLUMN",
        help="map a file column to name|address|instance|group|vendor|model|notes (repeatable)",
    )
    c.add_argument("--dry-run", action="store_true")
    c = cs.add_parser("add", help="one device")
    c.add_argument("node")
    c.add_argument("kind", choices=["bacnet", "distech-rest", "modbus"])
    c.add_argument("label")
    c.add_argument(
        "address",
        help="bacnet://10.0.0.11/202201, bacnet://10.0.0.201/101004?dnet=1010&dadr=04, or a URL",
    )
    c.add_argument("device_path", help="VOLTTRON device topic below devices/: campus/building/dev")
    c.add_argument("--instance", type=int, help="BACnet device instance (read from the URI)")
    c.add_argument("--group")
    c.add_argument("--tuning", help="tuning profile name; default: the kind's '1 min'")
    c.add_argument("--dry-run", action="store_true")
    c = cs.add_parser("set", help="change: --tuning, --enable/--disable, --group, --address")
    c.add_argument("connection", help="id, device path or label")
    c.add_argument("--tuning", help="a tuning profile of the connection's kind")
    c.add_argument("--enable", action="store_true")
    c.add_argument("--disable", action="store_true")
    c.add_argument("--group")
    c.add_argument("--address", help="a new address, e.g. the router filled in")
    c.add_argument(
        "--credential",
        help="the login it uses: a credential name or secret://plenum/NAME; '' detaches",
    )
    c.add_argument("--dry-run", action="store_true")
    c = cs.add_parser("remove", help="delete a device and its learned points")
    c.add_argument("connection", help="id, device path or label")
    c.add_argument("--dry-run", action="store_true")
    c = cs.add_parser("tuning", help="tuning profiles: list | add | assign")
    ts = c.add_subparsers(dest="tuning_action", required=True)
    t = ts.add_parser("list")
    t.add_argument("--kind")
    t = ts.add_parser("add")
    t.add_argument("kind", choices=["bacnet", "distech-rest", "modbus"])
    t.add_argument("name", help="e.g. '30 s', '5 min'")
    t.add_argument("--interval", type=int, required=True, help="seconds")
    t.add_argument("--cov", action="store_true")
    t.add_argument("--dry-run", action="store_true")
    t = ts.add_parser("assign", help="put connections on a profile")
    t.add_argument("profile")
    t.add_argument("connections", nargs="+")
    t.add_argument("--dry-run", action="store_true")
    c = cs.add_parser("list")
    c.add_argument("--node")
    c.add_argument("--group")
    c = cs.add_parser(
        "ping",
        help="does each device answer on its protocol from this host? sets its status",
    )
    c.add_argument("connection", nargs="+", help="ids, device paths or labels")
    c.add_argument("--local-address", help="this host's address (default: the node's host)")
    c.add_argument("--timeout", type=float, default=3.0)
    c = cs.add_parser(
        "learn",
        help="read devices' object lists (BACnet; needs plenum[bacnet]): one or more connections, "
        "or --node NODE for every device on it",
    )
    c.add_argument("connection", nargs="*", help="ids, device paths or labels")
    c.add_argument("--node", help="learn every enabled device on this node")
    c.add_argument("--group", help="with --node: only this group")
    c.add_argument(
        "--unlearned-only", action="store_true", help="with --node: skip devices already learned"
    )
    c.add_argument("--limit", type=int, default=50, help="at most this many per run (default 50)")
    c.add_argument("--local-address", default="host", help="this host's address, e.g. 10.0.0.5/24")
    c.add_argument("--timeout", type=float, default=5.0)
    c.add_argument("--dry-run", action="store_true")
    c = cs.add_parser("points", help="what a learn found on a device")
    c.add_argument("connection")
    c = cs.add_parser("export-config", help="write the node's platform-driver configs + push.sh")
    c.add_argument("node")
    c.add_argument("out", help="directory to write into")
    c.add_argument("--timezone", help="default: the 'timezone' setting, else UTC")
    c = cs.add_parser(
        "maintain",
        help="historian partitions: create ahead; delete samples past retention that are "
        "in the data foundation",
    )
    c.add_argument("--days-ahead", type=int, default=7)
    c.add_argument(
        "--keep-days",
        type=int,
        help="default: the admin's setting (Settings, Data foundation; 90 days)",
    )
    s.set_defaults(func=cmd_conn)

    s = sub.add_parser(
        "mech",
        help="Mechanical: equipment, its parts, and what feeds what (down to the rooms)",
    )
    ms = s.add_subparsers(dest="action", required=True)
    c = ms.add_parser("tree", help="the equipment, top-down from the plants")
    c.add_argument("--under", help="only what is in, or feeds, this location (a building)")
    c = ms.add_parser("add", help="a new equipment; --part-of or --fed-by places it")
    c.add_argument("name")
    c.add_argument("--class", dest="brick_class", default="brick:Equipment", help="a Brick class")
    c.add_argument("--part-of", help="the equipment it is a part of (a chiller of a plant)")
    c.add_argument("--fed-by", help="the equipment that feeds it (an AHU of a plant)")
    c.add_argument("--located-in", help="where it physically is (not what it serves)")
    c.add_argument("--on", action="append", help="a loop it is on (repeat for several)")
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser("add-loop", help="a new loop or system (a Brick Collection class)")
    c.add_argument("name")
    c.add_argument("--class", dest="brick_class", required=True, help="brick:Hot_Water_Loop …")
    c.add_argument("--system", help="the system this loop belongs to")
    c.add_argument("--located-in", help="the building it belongs to")
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser("loops", help="systems, their loops, and the equipment on each")
    c.add_argument("--under", help="only this building's")
    c = ms.add_parser("set", help="change an equipment's class or where it physically is")
    c.add_argument("target")
    c.add_argument("--class", dest="brick_class")
    c.add_argument("--located-in")
    c.add_argument("--no-location", action="store_true")
    c.add_argument("--dry-run", action="store_true")
    for name, text in (("link", "SUBJECT feeds OBJECT"), ("unlink", "take that link away")):
        c = ms.add_parser(name, help=f"{text} (equipment or a space); --part for hasPart")
        c.add_argument("subject", help="what feeds: an equipment, or a room (its exhaust box)")
        c.add_argument("object", help="what is fed: an equipment or a space")
        c.add_argument(
            "--part",
            action="store_true",
            help="OBJECT is a part of SUBJECT, or is on the loop SUBJECT, or is a loop of it",
        )
        if name == "link":
            c.add_argument(
                "--medium",
                help="what flows along a feeds link, a medium of ASHRAE 223: air, "
                "Water-ChilledWater (`plenum s223 mediums` lists them)",
            )
        c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser(
        "connect-loops",
        help="join LOOP to the loop that supplies it (a building's chilled water loop to the "
        "campus loop): the VIA equipment (a heat exchanger, or the pumps the campus water "
        "enters through) goes on both loops",
    )
    c.add_argument("loop")
    c.add_argument("supplied_by", help="the other loop (the campus loop)")
    c.add_argument("via", nargs="+")
    c.add_argument(
        "--direction",
        choices=["supplied_by", "supplies", "both"],
        help="state which way the water goes (stored; wins over what Plenum works out): "
        "LOOP is supplied_by the other, supplies it, or both ways. Left out: worked out",
    )
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser(
        "service",
        help="take an equipment out of service, or put it back: its points stop (or start "
        "again) being read; its parts follow",
    )
    c.add_argument("target")
    c.add_argument("status", choices=["out_of_service", "in_service"])
    c.add_argument("--date", help="the day it changed, YYYY-MM-DD (today when not given)")
    c.add_argument("--note", help="why")
    c.add_argument("--no-parts", action="store_true", help="leave its parts as they are")
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser(
        "generation",
        help="say whether a meter measures what the site produces, such as solar (yes), or "
        "what it uses (no); it changes no building total",
    )
    c.add_argument("meter")
    c.add_argument("generation", choices=["yes", "no"])
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser(
        "loop-direction",
        help="state which way the water goes between two joined loops, or with worked_out "
        "let Plenum work it out again",
    )
    c.add_argument("loop")
    c.add_argument("other")
    c.add_argument("direction", choices=["supplied_by", "supplies", "both", "worked_out"])
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser(
        "medium",
        help="say what flows along SUBJECT feeds OBJECT (a medium of ASHRAE 223); "
        "with no MEDIUM, take it away",
    )
    c.add_argument("subject")
    c.add_argument("object")
    c.add_argument("medium", nargs="?")
    c.add_argument("--dry-run", action="store_true")
    c = ms.add_parser(
        "import",
        help="build equipment from a table (CSV or .xlsx): a dry run unless --commit",
    )
    c.add_argument("file")
    c.add_argument("--column", action="append", metavar="COLUMN=HEADER", help="name=Tag")
    c.add_argument(
        "--type",
        action="append",
        metavar="VALUE=CLASS",
        help="what a type value means: VAV=brick:…",
    )
    c.add_argument(
        "--default", action="append", metavar="COLUMN=VALUE", help="for blank cells: located_in=…"
    )
    c.add_argument(
        "--exhaust-prefix", action="append", metavar="OLD=NEW", help="VAV-=EAV- names the partner"
    )
    c.add_argument(
        "--source", metavar="CODE", help="where the table's facts come from (cmms, tab-report-2015)"
    )
    c.add_argument("--show", type=int, default=50, help="problem rows to list")
    c.add_argument("--commit", action="store_true")
    c = ms.add_parser("fed-by", help="everything upstream of a room or an equipment")
    c.add_argument("target")
    c = ms.add_parser("classes", help="Brick's classes to pick from")
    c.add_argument("query", nargs="?")
    c.add_argument(
        "--kind", default="Equipment", choices=["Equipment", "Point", "Location", "Collection"]
    )
    c.add_argument("--under", help="only this class and below: brick:Loop, brick:System")
    c.add_argument("--limit", type=int, default=40)
    s.set_defaults(func=cmd_mech)

    s = sub.add_parser("serve", help="run the MCP server (the agent surface)")
    s.add_argument(
        "--transport",
        default="stdio",
        choices=["stdio", "streamable-http"],
        help="stdio only; over HTTP it is `plenum web`'s /mcp",
    )
    s.add_argument(
        "--lite",
        action="store_true",
        help="the light server: three tools that find and call all the others, for a "
        "client that sends its whole tool list to its model (over HTTP: /mcp/lite)",
    )
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser(
        "token", help="access tokens for the MCP endpoint over HTTP: add | list | revoke"
    )
    ts = s.add_subparsers(dest="action", required=True)
    t = ts.add_parser("add", help="make a token for a user (shown once)")
    t.add_argument("username")
    t.add_argument("name", help='what it is for: "Claude Desktop on my Mac"')
    t.add_argument("--days", type=int, default=90, choices=[30, 90, 365])
    t = ts.add_parser("list", help="tokens, whose they are, when they expire")
    t.add_argument("username", nargs="?")
    t = ts.add_parser("revoke", help="revoke a token by its id")
    t.add_argument("id")
    s.set_defaults(func=cmd_token)

    s = sub.add_parser(
        "mcp-builds",
        help="show or set whether a client connected over MCP may change the model (off "
        "unless turned on; also in Settings)",
    )
    s.add_argument("state", nargs="?", choices=["on", "off"])
    s.set_defaults(func=cmd_mcp_builds)

    s = sub.add_parser(
        "demo",
        help="build a made-up building in an empty Plenum, to look around; "
        "`demo values` writes made-up values for its points (docs/demo.md)",
    )
    s.add_argument(
        "what",
        nargs="?",
        choices=["building", "values"],
        default="building",
        help="building (the default): the sample building. values: made-up values for "
        "its points, a week back the first time and up to now each time after",
    )
    s.add_argument("--commit", action="store_true")
    s.add_argument(
        "--days", type=int, default=7, help="values: how far back the first run goes (1 to 30)"
    )
    s.set_defaults(func=cmd_demo)

    s = sub.add_parser(
        "backup",
        help="write the whole database to one file with pg_dump, checked (docs/backup.md)",
    )
    s.add_argument("--to", help="the folder backups are kept in (default: PLENUM_BACKUP_DIR)")
    s.add_argument(
        "--keep", type=int, help="delete this folder's older backups beyond the newest KEEP"
    )
    s.add_argument(
        "--without-samples",
        action="store_true",
        help="leave out the samples still held in Postgres (smaller; those already sent are "
        "in the data foundation)",
    )
    s.set_defaults(func=cmd_backup)

    s = sub.add_parser(
        "restore", help="put a backup back into the database; a dry run unless --commit"
    )
    s.add_argument("file")
    s.add_argument(
        "--replace", action="store_true", help="the database already holds Plenum: replace it"
    )
    s.add_argument("--commit", action="store_true")
    s.set_defaults(func=cmd_restore)

    s = sub.add_parser(
        "upgrade",
        help="bring this install to the latest release, or VERSION: download, install, "
        "migrate, restart; a dry run unless --commit",
    )
    s.add_argument("version", nargs="?", help="a release, as 0.46.0 (default: the latest)")
    s.add_argument(
        "--from",
        dest="from_dir",
        metavar="FOLDER",
        help="install from a release's files copied into FOLDER (the wheels and "
        "constraints.txt), for a host that cannot reach GitHub",
    )
    s.add_argument("--commit", action="store_true", help="do it (without: say what it would do)")
    s.add_argument("--force", action="store_true", help="install even an older or the same release")
    s.add_argument(
        "--no-restart",
        dest="restart",
        action="store_false",
        help="restart no service; the restarts are listed to do by hand",
    )
    s.add_argument(
        "--service",
        default=os.environ.get("PLENUM_WEB_SERVICE", upgrade_ops.WEB_SERVICE),
        help="the web app's systemd service (plenum-web, or PLENUM_WEB_SERVICE)",
    )
    s.add_argument(
        "--node-service",
        default=os.environ.get("PLENUM_NODE_SERVICE", upgrade_ops.NODE_SERVICE),
        help="a node's sync service on this host (plenum-node-sync, or PLENUM_NODE_SERVICE)",
    )
    s.add_argument(
        "--node-venv",
        action="append",
        metavar="PATH",
        help="a node's venv on this host whose node packages are upgraded too (repeatable; "
        "default: /home/volttron/venv where it has them)",
    )
    s.set_defaults(func=cmd_upgrade)

    s = sub.add_parser("web", help="run the HTTP API and the web app")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8420)
    s.set_defaults(func=cmd_web)

    args = p.parse_args(argv)
    try:
        # What a command changes is kept under the login that ran it (0.26.0,
        # docs/activity.md). `web` serves other people, each under their own
        # name; `serve` is an assistant on this host.
        if args.func is cmd_web:
            return args.func(args)
        with acting(_cli_actor(), "assistant" if args.func is cmd_serve else "cli"):
            return args.func(args)
    except ModuleNotFoundError as e:
        extra = _EXTRA_FOR_MODULE.get((e.name or "").split(".")[0])
        if extra is None:
            raise
        print(
            f"this command needs the '{extra}' extra, which is not installed. Install it "
            f'beside Plenum:\n  pip install "plenum-X.Y.Z-py3-none-any.whl[{extra}]"   '
            f'(from source: pip install ".[{extra}]")\nThen run the command again '
            "(docs/runbook.md, section 2).",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
