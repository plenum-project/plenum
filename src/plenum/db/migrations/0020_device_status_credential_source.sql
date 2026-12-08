-- 0020_device_status_credential_source
--
-- Device status. A device's status (unknown | ok | fail | disabled) is read
-- from two kinds of evidence: samples arriving in the historian (already in
-- `connection_status.last_sample_at`), and the last time Plenum itself asked
-- the device something — a ping or a learn. This stores the second.
--
-- Credentials by data source. A credential belongs to one kind of data
-- source (the `connection.kind` it logs in to) and is managed with that
-- source, not in Settings. Everything stored so far is a Distech REST login.

set search_path = plenum, public;

alter table connection
    add column check_ok     boolean,       -- the last ping or learn: answered?
    add column check_detail text,          -- what it said, or why it failed
    add column checked_at   timestamptz;

alter table credential
    add column source_kind text not null default 'distech-rest';

alter table credential_event
    add column source_kind text;           -- the credential's, kept after it is removed
update credential_event set source_kind = 'distech-rest' where credential is not null;
create index credential_event_source_idx on credential_event (source_kind, at desc);
