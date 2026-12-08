-- 0057: data quality, fix (0.20.5; docs/data-quality.md, Ways to fill, and
-- What a reader of the store gets).
--
-- A person fills a finding's range with values worked out by a method they
-- chose on the graph, or excludes it. Either is a correction, and this is
-- the first release that writes one to the store: the rows are changed in
-- `point_data` with `quality` set, the measured rows are kept in
-- `point_data_measured`, and every correction can be undone.
--
--   quality_correction   one row per correction: the finding, the point, the
--                        samples it covers, what was done and how, who and
--                        when, and when it was undone if it was. A row is
--                        never deleted: undo keeps the record.
--     state   writing    the store is being changed; a row left like this
--                        was interrupted and is put back by undoing it
--             done       the store holds the correction
--             undone     the measured rows are back
--             failed     the store refused; `error` says why
--
-- A finding's outcome can now be `fill`.
set search_path = plenum, public;

alter table quality_finding drop constraint quality_finding_outcome_check;
alter table quality_finding add constraint quality_finding_outcome_check
    check (outcome in ('source', 'exclude', 'dismiss', 'fill'));

create table quality_correction (
    id           uuid primary key default gen_random_uuid(),
    finding_id   uuid not null,          -- no foreign key: the record outlives the finding
    building_id  uuid not null,
    point_id     uuid not null,
    outcome      text not null check (outcome in ('fill', 'exclude')),
    method       text check (method in ('manual', 'hold', 'line', 'spread')),
    value        double precision,       -- manual: the value given
    first_ts     timestamp not null,     -- the first and last sample it covers (UTC)
    last_ts      timestamp not null,
    samples      integer not null,
    added        boolean not null,       -- the samples were added to a gap, not put over rows
    state        text not null default 'writing'
                 check (state in ('writing', 'done', 'undone', 'failed')),
    error        text,
    made_by      text,
    made_at      timestamptz not null default now(),
    undone_by    text,
    undone_at    timestamptz,
    check ((outcome = 'fill') = (method is not null)),
    check (last_ts >= first_ts)
);
create index quality_correction_point_idx on quality_correction (point_id, first_ts);
create index quality_correction_building_idx on quality_correction (building_id, made_at desc);
create index quality_correction_finding_idx on quality_correction (finding_id);
