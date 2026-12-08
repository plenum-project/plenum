-- 0.25.0: Alerts (docs/alerts.md).
--
-- A Diagnostics warning that has stood for a few minutes is sent out of
-- Plenum: to a webhook, by email, or both. This table is what was sent, so
-- that each warning is told once when it starts and once when it ends, and
-- so that the Diagnostics page can show the last ones.
--
--   alert          one row for each time a warning stood
--     warning_id   which figure, as Diagnostics names it: 'host/disk:/',
--                  'node:n1/stale', 'job/send'
--     text         the warning in words, as it read when it was last seen
--     first_seen   when the warning was first over its line
--     last_seen    when it was last seen over its line
--     opened_at    when it had stood long enough to be an alert; null
--                  while it is being held (a warning that goes away within
--                  the hold leaves no row)
--     opened_sent  when "started" was sent; null when there was nowhere to
--                  send it, or no send got through
--     closed_at    when it was taken as over; null while it stands
--     closed_sent  when "ended" was sent
--     tries        sends that failed for the notice now due
--     error        why the last send failed; null once one got through
--
-- Where alerts go is not here: addresses and the mail password are in the
-- app's secrets file, with the model's keys, so a dump carries none.

create table alert (
    id           bigint generated always as identity primary key,
    warning_id   text not null,
    text         text not null,
    first_seen   timestamptz not null,
    last_seen    timestamptz not null,
    opened_at    timestamptz,
    opened_sent  timestamptz,
    closed_at    timestamptz,
    closed_sent  timestamptz,
    tries        integer not null default 0,
    error        text
);

create unique index alert_standing on alert (warning_id) where closed_at is null;
create index alert_recent on alert (first_seen desc);
