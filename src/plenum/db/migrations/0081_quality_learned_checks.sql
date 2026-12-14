-- 0.37.0: checks that learn what is usual for a point (docs/data-quality.md,
-- Checks that learn).
--
-- A saved check is a condition somebody wrote, or, from here, one of three
-- that Plenum works out from each point's own history:
--     unusual   an hour far from what the point read in the two weeks before
--     pattern   an hour far from the same time of the week in the four weeks
--               before
--     shift     two days running moved the same way from the two weeks before
-- `method` says which, and `level` how far counts (low, normal, high). Such a
-- check has no condition (it is kept as ''); a written one has no method.
-- What they find is a finding of kind `custom` with the check's id, as a
-- written check's is.
set search_path = plenum, public;

alter table quality_check add column method text
    check (method in ('unusual', 'pattern', 'shift'));
alter table quality_check add column level text
    check (level in ('low', 'normal', 'high'));
alter table quality_check add constraint quality_check_learned_check
    check ((method is null) = (level is null) and (method is null or condition = ''));
