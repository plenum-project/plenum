"""Spatial vocabulary: column roles and room types.

`normalize()` is the one versioned function every match goes through, so a
learned alias and a shipped word meet on the same token.
"""

from __future__ import annotations

import re

VOCAB_VERSION = 1

# --- column roles ----------------------------------------------------------

ROLES = (
    "site_code",
    "site_name",
    "building_code",
    "building_name",
    "level",
    "room_code",
    "room_name",
    "room_type",
    "area",
    "attribute",  # keep as a provenanced attribute, no structural meaning
    "ignore",
)

# Header words that name a role. Matched on the normalized header; the first
# pattern that matches wins, so the specific come before the general.
_ROLE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("site_name", r"^(site|campus) ?name$"),
    ("site_code", r"^(site|campus)( ?(code|id|no|number))?$"),
    ("building_name", r"^(bldg|building|bl) ?name$"),
    ("building_code", r"^(bldg|building|bl)( ?(code|id|no|number))?$"),
    ("level", r"^(floor|level|fl|storey|story)( ?(code|id|no|number|name))?$"),
    ("room_name", r"^(room|rm|space) ?(name|description|desc)$"),
    ("room_code", r"^(room|rm|space)( ?(code|id|no|number))?$"),
    ("room_type", r"^(room|rm|space)? ?(type|use|function|category)( ?(code|name))?$"),
    (
        "area",
        r"^(gross |net |usable |chargeable |room |space |total )?(area|sq ?ft|sqm|sf)( ft2| m2)?$",
    ),
)

# Column names an export carries that are bookkeeping, not model.
_IGNORE_PATTERNS = (
    r"revision",
    r"comment",
    r"^old ",
    r"manager$",
    r"mgr$",
    r"prorate",
    r"^cost center",
)


def normalize(text: str) -> str:
    """Lower-case, strip punctuation and units marks, collapse whitespace."""
    t = text.strip().lower()
    t = t.replace("²", "2").replace("_", " ").replace("-", " ").replace(".", " ")
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def guess_role(header: str) -> tuple[str, str] | None:
    """(role, pattern) for a header, by the shipped vocabulary; None if unknown."""
    h = normalize(header)
    for role, pattern in _ROLE_PATTERNS:
        if re.match(pattern, h):
            return role, pattern
    for pattern in _IGNORE_PATTERNS:
        if re.search(pattern, h):
            return "ignore", pattern
    return None


def area_unit(header: str) -> str | None:
    h = normalize(header)
    if re.search(r"\b(ft2|sq ?ft|sf)\b", h):
        return "ft2"
    if re.search(r"\b(m2|sqm)\b", h):
        return "m2"
    return None


# --- room types ------------------------------------------------------------
#
# Room-type words a hospital or office export uses, to the REC class that
# fits and, where ASHRAE 170 has a word for it, the space type. Matched on
# the normalized value. Where REC has no class, `rec:Room` plus a space type
# (decisions.md 2026-11-02).

ROOM_CLASS: dict[str, str] = {
    "or": "rec:OperatingRoom",
    "operating room": "rec:OperatingRoom",
    "surgery": "rec:OperatingRoom",
    "procedure rm": "rec:TreatmentRoom",
    "procedure": "rec:TreatmentRoom",
    "exam": "rec:TreatmentRoom",
    "exam room": "rec:TreatmentRoom",
    "treatment": "rec:TreatmentRoom",
    "infusion rm": "rec:TreatmentRoom",
    "infusion": "rec:TreatmentRoom",
    "holding rm": "rec:TreatmentRoom",
    "pre op": "rec:TreatmentRoom",
    "preop": "rec:TreatmentRoom",
    "post op": "rec:TreatmentRoom",
    "pacu": "rec:TreatmentRoom",
    "recovery": "rec:TreatmentRoom",
    "triage": "rec:TreatmentRoom",
    "consult rm": "rec:TreatmentRoom",
    "consult": "rec:TreatmentRoom",
    "hearing test": "rec:TreatmentRoom",
    "telehealth": "rec:TreatmentRoom",
    "blood draw": "rec:TreatmentRoom",
    "wait": "rec:TreatmentWaitingRoom",
    "waiting": "rec:TreatmentWaitingRoom",
    "ct scan": "rec:RadiologyRoom",
    "ct": "rec:RadiologyRoom",
    "mri": "rec:RadiologyRoom",
    "x ray": "rec:RadiologyRoom",
    "radiation rm": "rec:RadiologyRoom",
    "ultrasound": "rec:RadiologyRoom",
    "reading lab": "rec:RadiologyRoom",
    "control rm": "rec:RadiologyRoom",
    "imaging": "rec:RadiologyRoom",
    "pharmacy": "rec:PharmacyRoom",
    "compounding": "rec:PharmacyRoom",
    "lab": "rec:Laboratory",
    "laboratory": "rec:Laboratory",
    "testing": "rec:Laboratory",
    "office": "rec:Office",
    "workstation": "rec:Office",
    "work rm": "rec:Office",
    "open office": "rec:Office",
    "conference": "rec:ConferenceRoom",
    "conf": "rec:ConferenceRoom",
    "meeting": "rec:ConferenceRoom",
    "multipurpose": "rec:MultiPurposeRoom",
    "corridor": "rec:Hallway",
    "circulation": "rec:Hallway",
    "hall": "rec:Hallway",
    "hallway": "rec:Hallway",
    "lobby": "rec:Lobby",
    "vestibule": "rec:Entrance",
    "entry": "rec:Entrance",
    "reception": "rec:Reception",
    "check out": "rec:Reception",
    "registration": "rec:Reception",
    "restrm all": "rec:Toilet",
    "restrm pat": "rec:Toilet",
    "restrm staf": "rec:Toilet",
    "restroom": "rec:Toilet",
    "toilet": "rec:Toilet",
    "bathrm staf": "rec:Bathroom",
    "bathroom": "rec:Bathroom",
    "shower": "rec:Bathroom",
    "storage": "rec:Storage",
    "supply": "rec:Storage",
    "closet": "rec:Storage",
    "linen": "rec:Storage",
    "sterile strg": "rec:Storage",
    "pat belongng": "rec:Storage",
    "equipment": "rec:Storage",
    "mech rm": "rec:ClimateControlRoom",
    "mechanical": "rec:ClimateControlRoom",
    "ahu rm": "rec:ClimateControlRoom",
    "elec rm": "rec:ElectricityRoom",
    "electrical": "rec:ElectricityRoom",
    "it data": "rec:DataServerRoom",
    "idf": "rec:DataServerRoom",
    "mdf": "rec:DataServerRoom",
    "server": "rec:DataServerRoom",
    "elevator": "rec:ElevatorShaft",
    "elev": "rec:ElevatorShaft",
    "stairs": "rec:Stairwell",
    "stair": "rec:Stairwell",
    "vert": "rec:ServiceShaft",
    "shaft": "rec:ServiceShaft",
    "janitor": "rec:CleaningRoom",
    "jan": "rec:CleaningRoom",
    "locker rm": "rec:LockerRoom",
    "locker": "rec:LockerRoom",
    "changing rm": "rec:LockerRoom",
    "lounge": "rec:Lounge",
    "team lounge": "rec:Lounge",
    "seating": "rec:Lounge",
    "lactation": "rec:MothersRoom",
    "sleep rm": "rec:RestingRoom",
    "on call": "rec:RestingRoom",
    "cafe": "rec:CafeteriaRoom",
    "cafe seating": "rec:CafeteriaRoom",
    "cafeteria": "rec:CafeteriaRoom",
    "pantry": "rec:Pantry",
    "refreshmnt": "rec:Pantry",
    "break rm": "rec:Pantry",
    "loading dock": "rec:LoadingReceivingRoom",
    "receiving": "rec:LoadingReceivingRoom",
    "workshop": "rec:Workshop",
    "shop": "rec:Workshop",
    "exercise": "rec:ExerciseRoom",
    "gym": "rec:ExerciseRoom",
}

SPACE_TYPE: dict[str, str] = {
    "or": "operating_room",
    "operating room": "operating_room",
    "surgery": "operating_room",
    "procedure rm": "procedure_room",
    "procedure": "procedure_room",
    "exam": "exam_room",
    "exam room": "exam_room",
    "treatment": "treatment_room",
    "triage": "triage",
    "pre op": "preop_holding",
    "preop": "preop_holding",
    "holding rm": "preop_holding",
    "post op": "recovery_room",
    "pacu": "recovery_room",
    "recovery": "recovery_room",
    "anteroom": "anteroom",
    "ante": "anteroom",
    "pharmacy": "pharmacy",
    "compounding": "pharmacy",
    "med rm": "medication_room",
    "medication": "medication_room",
    "clean util": "clean_workroom",
    "clean utility": "clean_workroom",
    "soiled util": "soiled_workroom",
    "soiled utility": "soiled_workroom",
    "soiled linen": "soiled_linen",
    "sterile strg": "sterile_storage",
    "sterile storage": "sterile_storage",
    "decontam rm": "sterile_processing",
    "decontamination": "sterile_processing",
    "cart wash": "sterile_processing",
    "spd": "sterile_processing",
    "lab": "lab",
    "laboratory": "lab",
    "ct scan": "imaging",
    "ct": "imaging",
    "mri": "imaging",
    "x ray": "imaging",
    "radiation rm": "imaging",
    "ultrasound": "imaging",
    "imaging": "imaging",
    "mech rm": "mechanical",
    "mechanical": "mechanical",
    "elec rm": "electrical",
    "electrical": "electrical",
    "storage": "storage",
    "janitor": "janitor",
    "jan": "janitor",
    "locker rm": "locker_room",
    "locker": "locker_room",
    "wait": "waiting",
    "waiting": "waiting",
    "nurse station": "nurse_station",
    "nurse stn": "nurse_station",
    "endoscopy": "endoscopy",
    "endo": "endoscopy",
    "bronchoscopy": "bronchoscopy",
    "trauma": "trauma",
    "autopsy": "autopsy",
    "dialysis": "dialysis",
    "physical therapy": "physical_therapy",
    "pt": "physical_therapy",
    "patient rm": "patient_room",
    "patient room": "patient_room",
    "icu": "icu",
    "aii": "aii_room",
    "isolation": "aii_room",
    "pe": "pe_room",
    "protective env": "pe_room",
    "ed exam": "ed_exam",
    "office": "office",
    "conference": "conference",
    "corridor": "corridor",
    "restrm all": "restroom",
    "restrm pat": "restroom",
    "restrm staf": "restroom",
    "restroom": "restroom",
}


def _lookup(table: dict[str, str], value: str) -> tuple[str, str] | None:
    """(canonical, method): exact on the normalized token, else with the
    'rm'/'room' suffix dropped."""
    t = normalize(value)
    if t in table:
        return table[t], "vocabulary"
    variants = (
        re.sub(r"\broom$", "rm", t),
        re.sub(r"\brm$", "room", t),
        re.sub(r"\b(rm|room)$", "", t).strip(),
    )
    for t2 in variants:
        if t2 and t2 != t and t2 in table:
            return table[t2], "vocabulary_normalized"
    return None


def guess_room_class(value: str) -> tuple[str, str] | None:
    return _lookup(ROOM_CLASS, value)


def guess_space_type(value: str) -> tuple[str, str] | None:
    return _lookup(SPACE_TYPE, value)
