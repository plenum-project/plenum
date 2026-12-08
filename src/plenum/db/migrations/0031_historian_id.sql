-- 0.11.1: an equipment's id in the system that holds its history today
-- (decisions 2026-11-10).
--
-- Plenum's own id is an equipment's identity. Where its history already
-- lives in another system — a historian, an analytics platform — that
-- system's record id is written on the equipment as an identifier, the way
-- a room carries its space-system code and a meter its meter ID. It is what
-- a published model is joined to existing time series by. Optional, and
-- unique: two equipment cannot claim one record.
set search_path = plenum, public;

insert into source_system (code, label, kind) values
    ('historian', 'Historian ID', 'bms')
on conflict (code) do nothing;
