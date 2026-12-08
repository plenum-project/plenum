-- 0042_building_wiki
--
-- 0.15.0: a wiki page per building (decisions 2026-11-17).
--
-- The model says what a building is made of. A wiki page says what the model
-- cannot: the naming conventions used in the building, its history, its
-- quirks. Words a person wrote, for a person or an agent to read before
-- working in the building. Never structure: what serves what, what is where
-- and what measures what stay in the model.
--
--   wiki_page      one page per building: Markdown, as last saved. No row:
--                  the building has no page.
--   wiki_revision  every save, kept: who, when, and the text as it was saved.
--                  An emptied page is a revision too (text ''), so a page
--                  that was taken down can be read and brought back.
--
-- A page is published as its own area of the building (`wiki`), by a person,
-- like the others.

set search_path = plenum, public;

create table wiki_page (
    building_id uuid primary key references location (id) on delete cascade,
    text        text not null check (btrim(text) <> ''),
    revision    integer not null,
    updated_by  text,
    updated_at  timestamptz not null default now()
);

create table wiki_revision (
    building_id uuid not null references location (id) on delete cascade,
    revision    integer not null,
    text        text not null,
    note        text,
    saved_by    text,
    saved_at    timestamptz not null default now(),
    primary key (building_id, revision)
);

alter table publish drop constraint publish_area_check;
alter table publish
    add constraint publish_area_check
    check (area in ('buildings', 'spatial', 'mechanical', 'utilities', 'wiki'));
