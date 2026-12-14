-- 0.35.0: three more ways to fill, and a check that knows the time of day.
--
-- quality_correction.method gains
--     typical   what the point usually reads at that time of the week
--     similar   worked out from another point that moves with it
--     file      values a person gave
-- `other_point` is the point a `similar` fill was worked out from, and
-- `source` the name of the file a `file` fill came from. Neither is needed
-- to undo a correction: they say, later, where its values came from.
--
-- quality_check.time_zone is where `hour` and `weekday` in a check's
-- condition are read (an IANA name). Nothing: the condition names neither.

alter table quality_correction drop constraint quality_correction_method_check;
alter table quality_correction add constraint quality_correction_method_check
    check (method in ('manual', 'hold', 'line', 'spread', 'typical', 'similar', 'file'));
alter table quality_correction add column other_point uuid;
alter table quality_correction add column source text;

alter table quality_check add column time_zone text;
