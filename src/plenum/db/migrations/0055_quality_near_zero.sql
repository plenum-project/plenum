-- 0.20.2: a value next to zero (3.5e-44, a negative zero) is the device's
-- zero, not a wrongly typed value. Take away what 0.20.1 found by calling
-- it one, and the flatlines at such a value, and have each building's
-- look-back window gone through again: a flat zero that is a finding is
-- found again as one, and a point that kept going bad becomes one finding.

delete from quality_finding where kind = 'range' and detail ? 'tiny';
delete from quality_finding
where kind = 'flatline' and abs(coalesce((detail ->> 'value')::double precision, 1)) < 1e-30
  and (detail ->> 'value')::double precision <> 0;
update quality_building set checked_through = null;
