-- 0.18.10: a Brick release is upgraded from the Ontology check page.
--
-- Until now a newer Brick went in on the host (`plenum brick-load --file`),
-- and nothing said what the new release changed for this model: which
-- findings are new, which approved deviations Brick no longer reports, which
-- still apply but under a rule Brick has reworded.
--
-- A release is now checked before it is loaded. The file an admin uploads is
-- kept here with what the check found (`brick_release_pending`: one row, the
-- last release checked and not loaded), so loading it does not check twice
-- and loads exactly the file that was checked. The release in use records
-- who loaded it, what it replaced and that summary.
set search_path = plenum, public;

alter table brick_release
    add column loaded_by text,
    add column previous  text,   -- what was in use before: 'Brick 1.4.4 (Brick.ttl, loaded 2026-11-13)'
    add column summary   jsonb;  -- what the release changed for the model, as checked before loading

create table brick_release_pending (
    one         boolean primary key default true check (one),
    version     text not null,
    source      text not null,            -- the file's name, not its path
    sha256      text not null,
    turtle      bytea not null,           -- gzip of the Turtle file
    summary     jsonb not null,
    checked_by  text not null check (btrim(checked_by) <> ''),
    checked_at  timestamptz not null default now()
);
