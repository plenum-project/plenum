-- 0.30.9: the placeholder source kind is gone.
--
-- Data sources listed a fourth polled kind that never had a driver: a device
-- of it could be named but not read. The direction for systems that collect
-- their own points is to have them publish over MQTT (docs/plan.md), so the
-- placeholder is removed and not replaced until that source is built.
--
-- A device of the removed kind cannot have been read, but one
-- may have been typed in. It is not deleted silently: the migration stops
-- and says so, and `plenum conn remove` takes it out first.
set search_path = plenum, public;

do $$
declare n integer;
begin
    select count(*) into n from connection
    where kind not in ('bacnet', 'distech-rest', 'modbus', 'sync');
    if n > 0 then
        raise exception
            '% device(s) of a source kind Plenum no longer has; remove them with `plenum conn remove` and run migrate again', n;
    end if;
end $$;

delete from tuning_profile
where kind not in ('bacnet', 'distech-rest', 'modbus', 'sync');

alter table connection drop constraint connection_kind_check;
alter table connection
    add constraint connection_kind_check
    check (kind in ('bacnet', 'distech-rest', 'modbus', 'sync'));

alter table tuning_profile drop constraint tuning_profile_kind_check;
alter table tuning_profile
    add constraint tuning_profile_kind_check
    check (kind in ('bacnet', 'distech-rest', 'modbus', 'sync'));
