-- 0003_space_types
--
-- Widen the ASHRAE 170 space-type vocabulary to what a hospital's space
-- export actually uses. Codes are Plenum's; labels follow the standard's
-- space names. Adopters add their own rows for their own standards.

set search_path = plenum, public;

insert into space_type (code, label, standard) values
    ('exam_room',        'Examination room',             'ASHRAE 170'),
    ('treatment_room',   'Treatment room',               'ASHRAE 170'),
    ('triage',           'Triage',                       'ASHRAE 170'),
    ('preop_holding',    'Pre-operative holding',        'ASHRAE 170'),
    ('recovery_room',    'Recovery room / PACU',         'ASHRAE 170'),
    ('anteroom',         'Anteroom',                     'ASHRAE 170'),
    ('medication_room',  'Medication room',              'ASHRAE 170'),
    ('sterile_storage',  'Clean / sterile storage',      'ASHRAE 170'),
    ('soiled_linen',     'Soiled linen / linen holding', 'ASHRAE 170'),
    ('janitor',          'Janitor closet',               'ASHRAE 170'),
    ('locker_room',      'Locker room',                  'ASHRAE 170'),
    ('waiting',          'Waiting room',                 'ASHRAE 170'),
    ('nurse_station',    'Nurse / team station',         'ASHRAE 170'),
    ('endoscopy',        'Endoscopy',                    'ASHRAE 170'),
    ('bronchoscopy',     'Bronchoscopy',                 'ASHRAE 170'),
    ('trauma',           'Trauma room',                  'ASHRAE 170'),
    ('lab_general',      'Laboratory, general',          'ASHRAE 170'),
    ('autopsy',          'Autopsy',                      'ASHRAE 170'),
    ('dialysis',         'Dialysis treatment',           'ASHRAE 170'),
    ('physical_therapy', 'Physical therapy',             'ASHRAE 170')
on conflict (code) do nothing;
