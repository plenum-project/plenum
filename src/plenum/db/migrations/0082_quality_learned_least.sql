-- 0.38.0: a check that learns can be told the least that matters.
--
-- Tried on a real building, "unusual" flagged a room held within a fifth of a
-- degree for reading half a degree higher: far, counted in the room's own
-- spread, and of no interest to anybody. `least` is the smallest difference
-- from what is usual that its owner wants to hear about, in the point's own
-- unit (2: two degrees). Nothing: Plenum's own floor decides
-- (plenum.ops.quality_learn). Only a check with a method has one.
set search_path = plenum, public;

alter table quality_check add column least double precision
    check (least is null or (least >= 0 and method is not null));
