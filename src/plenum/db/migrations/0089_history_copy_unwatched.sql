-- 0.45.2: copying past data no longer counts as a change to the model.
--
-- `history_copy` holds one row a building and month of past data copied into
-- point data. Plenum writes it itself, month after month, while a request for
-- past data goes: over hours for a long history. It was watched (0068), so
-- each month moved the model's count, and Home and Publish worked the whole
-- model out again on every load for as long as the copy ran: seconds a page
-- on an install of many buildings. Nothing that is kept until the model
-- changes reads this table.

set search_path = plenum, public;

select unwatch_model('history_copy');
