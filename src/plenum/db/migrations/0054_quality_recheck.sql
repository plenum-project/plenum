-- 0.20.1: the counter check's "leap" rule was wrong (it called equipment
-- starting up a leap), and a value too near zero to be a reading is now a
-- range finding. Take away the leaps the old rule found and have each
-- building's look-back window gone through again with the rules as they
-- are now. Seeing a finding again does not add it twice, so the rest stay
-- as they are.

delete from quality_finding where kind = 'counter' and detail ->> 'how' = 'leap';
update quality_building set checked_through = null;
