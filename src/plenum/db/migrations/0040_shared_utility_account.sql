-- 0040_shared_utility_account
--
-- 0.13.3: several meters may carry one utility account (decisions
-- 2026-11-16). A utility bills an account, and one account can cover many
-- meters; the owner's own meter ID is what is unique per meter and what
-- joins a meter to billing data.
--
-- Until now an identifier's value was on one entity only, for every system
-- (0001: primary key (source_system, external_id)). That stays the rule,
-- and stays enforced here, for every system except the ones marked as
-- shared:
--
--   source_system.shared_ids   true when several entities may carry the same
--                              value in this system. Set for
--                              `utility-account`; false for everything else
--                              (a room code, a historian id, a meter ID).
--   identifier.shared          the system's mark, copied onto the row by a
--                              trigger, so the uniqueness rule can be an
--                              index (an index cannot read another table).
--
-- An entity still has at most one value per system: that is now the
-- primary key.

set search_path = plenum, public;

alter table source_system
    add column shared_ids boolean not null default false;

update source_system set shared_ids = true where code = 'utility-account';

alter table identifier
    add column shared boolean not null default false;

update identifier i set shared = true
from source_system s
where s.code = i.source_system and s.shared_ids;

create function identifier_set_shared() returns trigger
language plpgsql as $$
begin
    select s.shared_ids into new.shared from plenum.source_system s
    where s.code = new.source_system;
    return new;
end;
$$;

create trigger identifier_shared_trg
    before insert or update of source_system, shared on identifier
    for each row execute function identifier_set_shared();

alter table identifier drop constraint identifier_pkey;
alter table identifier drop constraint identifier_entity_id_source_system_key;
alter table identifier add primary key (entity_id, source_system);

-- one entity per value, in every system that is not shared
create unique index identifier_system_external_idx
    on identifier (source_system, external_id) where not shared;
-- the lookup by value, for the shared ones
create index identifier_shared_external_idx
    on identifier (source_system, external_id) where shared;
