-- 0.45.2: what a virtual point does at a step where an input has no reading
-- (docs/data-integration.md, When an input has no reading).
--
-- Until now an input counted at a step with its latest sample, if that was no
-- older than its limit (three steps or more). That is right for a level, a
-- temperature or a power, and wrong for a quantity used in an interval, the
-- energy, water or gas of one hour: the hour before was used again, and the
-- total counted consumption nobody measured.
--
--   virtual_point.missing    'carry': an input's latest reading counts while
--                            it is inside its limit (as before)
--                            'gap': a step has a value only when every input
--                            has a reading of its own inside that step;
--                            nothing is carried from the step before
--   virtual_template.missing the same, for each point the template makes
--
-- Every existing virtual point and template keeps 'carry': an upgrade changes
-- no one's values. The setting is part of what a virtual point's numbers mean
-- (its setup hash, as the formula and the step are): changing it holds the
-- point until the building's points are published again, and its whole
-- history is then worked out again.

set search_path = plenum, public;

alter table virtual_point
    add column missing text not null default 'carry' check (missing in ('carry', 'gap'));

alter table virtual_point_formula
    add column missing text check (missing in ('carry', 'gap'));

alter table virtual_template
    add column missing text not null default 'carry' check (missing in ('carry', 'gap'));

-- a person sets it: it moves the model's count as the formula does (0067)
select unwatch_model('virtual_point');
select watch_model('virtual_point', 'formula, inputs, step_s, template_id, missing');
