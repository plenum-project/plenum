-- 0.34.1: fill a whole outage in one go.
--
-- Corrections made together (every point of an outage, or of a line of
-- several points, filled with Plenum's suggestion) carry the same `batch`:
-- History lists them as one line, and one undo takes them all back.
set search_path = plenum, public;

alter table quality_correction add column batch uuid;
create index quality_correction_batch_idx on quality_correction (batch) where batch is not null;
