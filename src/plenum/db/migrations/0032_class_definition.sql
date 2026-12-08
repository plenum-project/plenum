-- 0.11.2: what a class means, in the ontology's own words.
--
-- A class was picked on its name and its parent alone. Two names can read
-- alike and mean different things (a packaged water source heat pump and a
-- packaged air source one), and an agent choosing between them had nothing
-- else to go on. Brick publishes a definition for most classes
-- (skos:definition); it is kept beside the class and shown wherever a class
-- is picked. Filled by `plenum brick-load`; null until that is run again, and
-- for a class the release does not define or the owner added.
set search_path = plenum, public;

alter table brick_class add column if not exists definition text;
