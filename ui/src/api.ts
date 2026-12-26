// Typed access to the Plenum HTTP API (src/plenum/web.py). Every call maps
// to one operation in plenum.ops; shapes mirror the ops dataclasses.

export type Count = { have: number; population: number; gap: number };

// The Brick check (validate_brick) and approved deviations from Brick.
export type BrickNode = { id: string; name: string; curie: string; building: string | null };
export type BrickFinding = {
  severity: "violation" | "warning";
  subject: BrickNode;
  path: string;
  object: BrickNode | null;
  component: string;
  message: string;
  said: string;
};
// Points whose class says less than their names do (0.42.0)
export type TooGeneralFinding = {
  point_id: string;
  point: string;
  owner: string;
  building: string;
  device_name: string | null;
  curie: string;
  kind: string;
  says: string;
  suggest: string | null;
};
export type TooGeneralResult = {
  findings: TooGeneralFinding[];
  by_kind: Record<string, number>;
  checked: number;
  left?: number;
  problems: string[];
};
export type SetpointToLink = {
  point_id: string;
  point: string;
  owner: string;
  building: string;
  curie: string;
  candidates: { id: string; name: string }[];
  suggest: { id: string; name: string } | null;
};
export type SetpointsResult = {
  findings: SetpointToLink[];
  linked: number;
  checked: number;
  problems: string[];
};
export type SetpointPair = { setpoint: string; sensor: string };
// the links made (0.45.3)
export type SetpointLink = {
  setpoint_id: string;
  setpoint: string;
  owner: string;
  building: string;
  sensor_id: string;
  sensor: string;
  sensor_owner: string;
};
export type SetpointLinksResult = { links: SetpointLink[]; problems: string[] };
export type LinkManyResult = {
  committed: boolean;
  linked: { setpoint: string; sensor: string }[];
  problems: string[];
};
// Needs attention (0.45.4): one list of sentences for a building's points
export type AttentionKind = "type" | "setpoint" | "unit";
export type AttentionLine = {
  kind: AttentionKind;
  point_id: string;
  point: string;
  owner: string;
  owner_id: string;
  building: string;
  curie: string;
  class_label: string;
  text: string;
  ask: string;
  // type: {how: "part", curie, label, part_name}; setpoint: the sensor {id, name}; unit: {unit, why}
  suggest: { how?: "part" | "class"; curie?: string; label?: string; part_name?: string; id?: string; name?: string; unit?: string; why?: string } | null;
  candidates: { id: string; name: string }[];
  finding: string | null;
  store: "flowing" | "held" | "not published" | "";
  device_unit: string | null;
};
export type AttentionGroup = { key: string; kind: AttentionKind; lines: AttentionLine[] };
export type AttentionLeft = { kind: "type" | "unit"; point_id: string; point: string; owner: string; building: string };
export type AttentionResult = {
  building: { id: string; name: string } | null;
  counts: Record<AttentionKind, number>;
  groups: AttentionGroup[];
  matched: SetpointLink[];
  left: AttentionLeft[];
  not_asked: number;
  problems: string[];
};
export type LeaveResult = { committed: boolean; changed: { id: string; name: string }[]; unchanged: number; problems: string[] };
export type UnlinkManyResult = { committed: boolean; unlinked: { setpoint: string; sensor: string }[]; problems: string[] };
export type PointMove = { point: string; to?: string; new_part?: { name: string; brick_class: string } };
export type MoveResult = {
  committed: boolean;
  moved: { id: string; point: string; from: string; to: string }[];
  parts_made: { id: string; name: string; class: string; part_of: string }[];
  problems: string[];
};

export type BrickDeviation = Omit<BrickFinding, "severity"> & {
  id: string;
  reason: string;
  approved_by: string;
  approved_at: string;
  revoked_by: string | null;
  revoked_at: string | null;
};
export type BrickCheckResult = {
  ok: boolean;
  violations: string[];
  warnings: string[];
  brick: string;
  triples: number;
  summary: Record<string, number>;
  findings: BrickFinding[];
  deviations: BrickDeviation[];
  stale: BrickDeviation[];
};
// The Brick in use, and a newer release checked against the model (0.18.10)
export type BrickClassChange = {
  curie: string;
  label: string;
  entities: number;
  change: "deprecated" | "removed";
  replaced_by: string | null;
};
export type BrickTally = { violations: number; warnings: number; approved: number };
// what a release changes for the model, as checked before it is loaded
export type BrickUpgradeSummary = {
  was: string; // the Brick in use when it was checked
  version: string;
  source: string;
  sha256: string;
  classes: { before: number; after: number; added: number; removed: number; newly_deprecated: number };
  model_classes: BrickClassChange[];
  before: BrickTally;
  after: BrickTally;
  new_findings: BrickFinding[];
  resolved_findings: BrickFinding[];
  stale: BrickDeviation[]; // approved, and the release no longer reports them
  reworded: { deviation: BrickDeviation; was: string; now: string; severity: string }[];
  approvals_kept: number;
  checked_by: string;
  checked_at?: string;
};
export type BrickRelease = {
  brick: string;
  packaged: boolean;
  version: string | null;
  source: string | null;
  sha256: string | null;
  loaded_at: string | null;
  loaded_by: string | null;
  previous: string | null;
  classes: number;
  deprecated: number;
  deprecated_in_use: BrickClassChange[];
  summary: BrickUpgradeSummary | null;
  pending: {
    version: string;
    source: string;
    sha256: string;
    checked_by: string;
    checked_at: string;
    summary: BrickUpgradeSummary;
  } | null;
};
export type BrickUpgradeResult = {
  ok: boolean;
  action: string;
  committed: boolean;
  summary: BrickUpgradeSummary | null;
  release: BrickRelease | null;
  problems: string[];
  notes: string[];
};

export type DeviationEdit = {
  ok: boolean;
  committed: boolean;
  deviations: BrickDeviation[];
  problems: string[];
};

export type Attribute = {
  key: string;
  value: unknown;
  unit: string | null;
  source_system: string;
  confidence: number;
  source_ref: string | null;
};

export type SourceView = {
  external_id: string;
  name: string | null;
  parent_external_id: string | null;
};

export type OperatorEdit = {
  id: number;
  action: EditAction;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  edited_by: string | null;
  note: string | null;
  created_at: string;
};

export type AttributeDef = {
  key: string;
  label: string;
  datatype: "text" | "number" | "integer" | "boolean";
  unit: string | null;
  applies_to: string[];
  brick_property: string | null;
  haystack_tag: string | null;
  grp: string;
  ordinal: number;
  origin: "plenum" | "operator";
  quantity_kind?: string | null; // the QUDT quantity kind a number is (0.49.0)
  aspects?: string[]; // ASHRAE 223 aspects: Nominal for a design value, Rated for a nameplate one
  choices: string[] | null; // a standard list the value must come from
};

// A fact the site defined for itself (0.45.0): a design fact, say
export type SiteFact = {
  key: string;
  label: string;
  datatype: AttributeDef["datatype"];
  unit: string | null;
  applies_to: { curie: string; label: string }[];
  values: number; // how many things have a value for it
  created_at: string | null;
};

export type Node = {
  id: string;
  name: string;
  curie: string;
  space_type: string | null;
  identifiers: Record<string, string>;
  attributes: Attribute[];
  children: Node[];
  child_count: number;
  origin: "source" | "operator";
  name_origin: "source" | "operator";
  parent_origin: "source" | "operator";
  sources: Record<string, SourceView>;
  edits: OperatorEdit[];
  defs: AttributeDef[];
  all_attributes: Attribute[];
  kind: "location" | "equipment" | "point";
  // out of view (0.13.1): a hidden building, what is under one, or a site with
  // every building hidden; `hidden_set` is the building's own setting
  hidden?: boolean;
  hidden_set?: boolean;
  hidden_children?: number; // locations under it that are out of view
  aliases?: string[]; // a building's other names (an equipment's and a meter's are on their own types)
  connection: NodeConnection | null; // equipment: the device that IS it
  point: NodePoint | null; // point: where it is read from
};

export type NodeConnection = {
  id: string;
  label: string;
  kind: string;
  address: string;
  device_path: string;
  node: string;
  learned_points: number;
  bound_points: number;
  last_sample_at: string | null;
};

export type NodePoint = {
  topic: string | null;
  kind: string;
  unit: string | null;
  writable: boolean;
  source_name: string | null;
  external_id: string | null;
  connection: string | null;
  connection_id: string | null;
  equipment: string | null; // the equipment whose point it is, if one
  located_in_id: string | null; // where an equipment's point physically is
  located_in: string | null;
  unit_origin: "source" | "operator"; // whose unit it is: the device's, or set on the point
  source_unit: string | null; // the unit the device reports
  source_unit_raw: string | null; // as the device spells it
  class_label: string | null; // what it is, in words, without the qualifier
  owner_id: string | null; // the equipment or space whose point it is
  owner: string | null;
  last_ts: string | null;
  last_value: string | null;
  // is it being sampled, and since when is there history (0.18.10)
  sampling: "ok" | "stale" | "never" | "disabled" | "unbound" | "synced"; // synced: a sync source's point (0.30.8)
  sampling_why: string;
  historian_id?: string | null; // its record id in the system that holds its history (0.30.8)
  data_source?: string | null; // the data source it comes through, by name (0.30.8)
  synced?: boolean; // that source is a sync source: its device is a site of the source
  interval_s: number | null;
  first_ts: string | null; // the oldest sample still kept
  object: string | null; // the object on the device, short: AV1, BI3
  // which of its samples go to the data foundation, and the rule that says so (0.19.1)
  kept: string | null;
  kept_by: string | null;
  kept_default: boolean | null; // the rule is a default (by kind of value), not one for a class
  // how its number is made from what the device sends (0.21.0); null: as sent
  adjust: PointAdjust | null;
  last_raw: string | null; // the latest sample as the device sent it
  formula?: string | null; // a virtual point's formula; null: read from a device
  // a running total, like a meter's dial, and who says so: the point's own mark, or its class and source (0.49.1)
  totalized: boolean | null; // null: an energy or usage point no device sends, and nobody has said
  totalized_from: "point" | "default";
};

export type PointAdjust = {
  multiply: number | null;
  divide: number | null;
  add: number | null;
  convert_from: string | null; // the unit the device's value is in
  words: string; // "divided by 10, °F to °C"
};

// a virtual point (0.21.0): worked out from other points by a formula
export type VirtualInput = {
  id: string;
  name: string;
  owner: string | null;
  unit: string | null;
  virtual: boolean;
  written?: string; // as the formula writes it, inside the brackets (0.42.0)
  synced_every_s?: number | null; // from a sync source: how far apart its samples usually are (0.42.0)
  values?: [string, number][];
};
// a meter on the virtual point form: above it, under it, and their sum (0.42.0)
export type VirtualMeterRef = { id: string; name: string; building: string | null; meter_id: string | null; utility: string | null; virtual: boolean };
export type VirtualMeterPoint = { id: string; name: string; brick_class: string; class_label: string; unit: string | null; kind: string; ref: string };
export type VirtualMeter = {
  meter: VirtualMeterRef | null;
  parent?: VirtualMeterRef | null;
  submeters?: (VirtualMeterRef & { measures: string[]; points: VirtualMeterPoint[] })[];
  usage?: { brick_class?: string; formula: string | null; missing: string[]; note: string | null } | null;
  why_no_total?: string | null;
  problems?: string[];
};
export type VirtualPoint = {
  id: string;
  name: string;
  curie: string;
  class_label: string;
  unit: string | null;
  owner_id: string;
  owner: string;
  building_id: string | null;
  formula: string; // as it reads now, with its points' present names
  inputs: VirtualInput[];
  template_id?: string | null; // the template that made it
  template?: string | null;
  step_s: number;
  missing?: Missing; // what a step does when an input has no reading (0.45.2)
  state: "not published" | "held" | "waiting" | "calculating" | "up to date" | "stopped";
  words: string;
  calculated_through: string | null;
};
// a virtual point template (0.22.1): one virtual point for every equipment of a kind
export type VirtualTemplate = {
  id: string;
  name: string;
  for_class: string;
  for_label: string;
  brick_class: string;
  class_label: string;
  point_name: string;
  unit: string | null;
  step_s: number | null; // null: each point takes its inputs' longest interval
  formula: string;
  missing?: Missing;
  made: number;
  could: number;
  cannot: number;
};
// one equipment a template is for: will | has | cannot | changed | same | kept
export type TemplatePlace = {
  equipment_id: string;
  equipment: string;
  building_id: string | null;
  building: string | null;
  state: string;
  why: string | null;
  point_id: string | null;
  formula: string | null;
};
export type TemplateResult = { committed: boolean; template: VirtualTemplate | null; places: TemplatePlace[]; counts: Record<string, number>; problems: string[]; notes: string[] };
export type TemplateCheck = { ok: boolean; problems: string[]; places: TemplatePlace[]; formula: string | null; for_label?: string; can?: number; cannot?: number };
export type TemplatePoints = {
  ok: boolean;
  problems: string[];
  equipment: number; // how many equipment are of the kind
  // a Brick class or a point's name, on how many of them it means one point, and on how many several
  points: { text: string; what: "class" | "name"; on: number; several: number; units: string[] }[];
};
type TemplateBody = { name?: string; for_class?: string; brick_class?: string; point_name?: string; unit?: string; formula?: string; step_s?: number; missing?: Missing };
// when an input has no reading for a step: carry its last reading, or leave the step empty (0.45.2)
export type Missing = "carry" | "gap";
export type VirtualCheck = {
  ok: boolean;
  formula: string;
  step_s: number;
  suggested_step_s?: number | null;
  missing?: Missing;
  suggested_missing?: Missing; // what the point's class suggests
  inputs: VirtualInput[];
  notes: string[];
  problems: string[];
};
export type VirtualPreview = VirtualCheck & {
  values: [string, number, boolean][]; // time, value, worked out from an estimate
  samples: number;
  estimated: number;
  start: string | null;
  end: string | null;
};
export type VirtualProposal = { owner: string; owner_name: string; brick_class: string; class_label: string; name: string; unit: string | null; formula: string };
type VirtualBody = { brick_class?: string; name?: string; unit?: string; formula?: string; step_s?: number | null; missing?: Missing };
type VirtualAsk = { owner: string; formula: string; step_s?: number | null; point?: string | null; missing?: Missing | null; brick_class?: string | null };

// a point's samples already in the store, by the adjustment they were sent under (0.21.0)
export type PointHistory = {
  point: string;
  unit: string | null;
  now: string | null; // the present adjustment in words; null: as the device sends it
  stretches: { after: string; through: string | null; words: string | null }[];
  corrections: {
    id: string;
    since: string | null; // null: from the first sample
    through: string;
    samples: number;
    words: string | null;
    state: "writing" | "done" | "undoing" | "undone" | "failed";
    by: string | null;
    at: string;
    can_undo: boolean;
  }[];
  can_correct: boolean;
  why_not: string | null;
  problems: string[];
};
export type PointHistoryChange = { samples: number; note: string; committed: boolean; problems: string[] };

// one model point in the list of a building's points (0.21.0, Data integration)
export type PointRow = {
  id: string;
  name: string;
  curie: string;
  class_label: string;
  kind: string;
  unit: string | null;
  unit_origin: "source" | "operator";
  owner_id: string;
  owner: string;
  owner_kind: "equipment" | "meter" | "room" | "loop" | "system";
  building_id: string;
  building: string;
  device: string | null;
  device_name: string | null;
  device_unit: string | null;
  adjustment: string | null;
  store: "flowing" | "held" | "not published";
  // 0.45.4: why a number point with no unit is not missing one
  unitless: "point" | "class" | null;
  // 0.49.1: a running total, and whether that is the point's own mark or the default
  totalized: boolean | null; // null: an energy or usage point no device sends, and nobody has said
  totalized_from: "point" | "default";
};

export type PointsResult = {
  building: { id: string; name: string } | null;
  total: number;
  points: PointRow[];
  no_unit: number;
  held: number;
  unplaced: string[];
  problems: string[];
};

export type SetPointsResult = {
  committed: boolean;
  changed: { id: string; name: string }[];
  unchanged: number;
  problems: string[];
};

export type EditAction =
  | "rename"
  | "move"
  | "create"
  | "remove"
  | "restore"
  | "link"
  | "unlink"
  | "set_attribute"
  | "clear_attribute"
  | "define_attribute"
  | "remove_attribute_def"
  | "create_equipment"
  | "bind"
  | "bind_connection"
  | "unbind"
  | "hide"
  | "show"
  | "add_alias"
  | "remove_alias";

export type EditResult = {
  action: EditAction;
  committed: boolean;
  target: { id: string; name: string; curie: string; external_id: string | null } | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  descendants: number;
  problems: string[];
  notes?: string[]; // worth reading, not a failure: another thing going by the same alias
};

export type EditIn = {
  action: EditAction;
  target?: string;
  name?: string;
  parent?: string | null;
  brick_class?: string;
  space_type?: string | null;
  source?: string;
  external_id?: string;
  key?: string;
  value?: string | number | boolean | null;
  unit?: string | null;
  alias?: string; // add_alias / remove_alias
  label?: string;
  datatype?: string;
  applies_to?: string[];
  haystack_tag?: string | null;
  location?: string | null; // create_equipment
  connection?: string | null; // create_equipment / bind_connection
  point?: string | null; // bind (a learned point id) / unbind (a model point)
  note?: string;
  commit?: boolean;
};

export type BindResult = {
  action: string;
  committed: boolean;
  target: Sample | null;
  points: Sample[];
  problems: string[];
};

// --- acquisition: nodes, connections, learned points ---------------

export type AcqNode = {
  id: string;
  code: string;
  label: string;
  host: string | null;
  connections: number;
  enabled: number;
  bound_points: number;
  last_sample_at: string | null;
  samples_24h: number | null;
  // the node's own fetch of its device configs (0.18.0)
  config: "never" | "current" | "behind" | "error";
  config_applied_at: string | null;
  config_checked_at: string | null;
  config_error: string | null;
};

export type Connection = {
  id: string;
  node: string;
  kind: string;
  label: string;
  group: string | null;
  address: string;
  device_instance: number | null;
  route_unknown: boolean;
  credential: string | null; // the login it uses, by name
  status: "unknown" | "ok" | "fail" | "disabled";
  status_detail: string | null; // why
  status_at: string | null; // when the evidence is from
  device_path: string;
  tuning_id: string;
  tuning: string;
  interval_s: number;
  use_cov: boolean;
  enabled: boolean;
  equipment_id: string | null;
  vendor: string | null;
  model: string | null;
  learned_points: number;
  bound_points: number;
  learned_at: string | null;
  pushed_at: string | null;
  last_sample_at: string | null;
};

export type TuningProfile = {
  id: string;
  kind: string;
  name: string;
  interval_s: number;
  use_cov: boolean;
  config: Record<string, unknown>;
  connections: number;
};

export type LearnedPoint = {
  id: string;
  external_id: string;
  name: string;
  kind: string | null;
  unit: string | null;
  writable: boolean;
  description: string | null;
  bound_to: string | null;
  missing: boolean;
  unit_raw: string | null; // what the source calls its unit; set with unit null = unmapped
  object: string | null; // the object on the device, short: AV1, BI3; a Modbus register: HR100
};

export type Unit = { symbol: string; name: string; quantity: string; qudt_iri: string | null };
export type MapUnitResult = { raw: string; unit: string | null; committed: boolean; points: number; model_points: number; problems: string[] };

export type WriteResult = {
  action: string;
  committed: boolean;
  id: string | null;
  after: Record<string, unknown>;
  problems: string[];
};

export type ImportConnectionsResult = {
  committed: boolean;
  node: string;
  created: number;
  updated: number;
  route_unknown: number;
  networks_seen: Record<string, number>;
  problems: string[];
  notes: string[];
};

export type LearnResult = {
  connection: string;
  committed: boolean;
  created: number;
  updated: number;
  missing: number;
  problems: string[];
};

export type ModbusPoint = {
  id: string;
  register: string;
  name: string;
  table: string;
  address: number;
  data_type: string;
  byte_order: string;
  word_swap: boolean;
  scale: number;
  unit: string | null;
  writable: boolean;
  description: string | null;
  bound_to: string | null;
  value: number | boolean | null; // a live read
  raw: number[] | null;
  problem: string | null;
};
export type ModbusReading = {
  address: number;
  data_type: string;
  byte_order: string;
  word_swap: boolean;
  value: number | null;
  plausible: boolean;
};
export type ModbusReadResult = {
  connection: string;
  value: number | boolean | null;
  raw: number[];
  interpretations: ModbusReading[];
  problems: string[];
};
export type ModbusParams = {
  table: string;
  address: number;
  data_type: string;
  byte_order: string;
  word_swap: boolean;
  scale: number;
};

export type TemplatePoint = Omit<ModbusPoint, "id" | "register" | "bound_to" | "value" | "raw" | "problem">;
export type ModbusTemplate = {
  id: string;
  name: string;
  description: string | null;
  vendor: string | null;
  model: string | null;
  point_count: number;
  updated_at: string | null;
  points: TemplatePoint[];
};
export type ApplyTemplateResult = {
  template: string;
  committed: boolean;
  created: number;
  skipped: number;
  devices: { connection: string; created: number; skipped: string[]; problem: string | null }[];
  problems: string[];
};

export type PingLine = {
  id: string | null;
  connection: string;
  kind: string | null;
  ok: boolean;
  ms: number | null;
  detail: string | null;
};

export type PingResult = {
  requested: number;
  answered: number;
  failed: number;
  results: PingLine[];
  problems: string[];
};

export type ConfigExportResult = {
  node: string;
  out_dir: string;
  devices: { device_path: string; label: string; points: number }[];
  deleted: string[];
  skipped: string[];
  script: string;
  script_text: string;
};

export type TreeResult = { roots: Node[]; depth: number; nodes: number };

export type Sample = { id: string; name: string; curie: string; external_id: string | null };

export type CheckResult = {
  code: string;
  stage: string;
  severity: "blocking" | "advisory";
  description: string;
  closes_by: string;
  count: Count;
  samples: Sample[];
};

export type CompletenessResult = {
  site: string | null;
  site_ids: string[];
  stage: string | null;
  checks: CheckResult[];
  passes: boolean;
  blocking_gaps: string[];
};

export type StatusResult = {
  by_class: { curie: string; entities: number }[];
  roots: number;
  missing_from_source: number;
  migrations_pending: string[];
  simulated_values?: boolean;
};

export type ProposalGroup = {
  group_key: string;
  kind: string;
  method: string;
  proposed: Record<string, unknown>;
  count: number;
  confidence: number;
  ids: number[];
  subjects: Record<string, unknown>[];
  evidence: unknown;
};

export type ProposalsResult = { scope: string; status: string; groups: ProposalGroup[]; total: number };

export type Scope = { scope: string; pending: number; total: number; last: string };

export type Vocabulary = {
  column_roles: string[];
  space_types: { code: string; label: string; standard: string }[];
  location_classes: { curie: string; label: string }[];
  proposal_kinds: string[];
};

export type ColumnInfo = {
  name: string;
  index: number;
  non_empty: number;
  distinct: number;
  type: string;
  unique: boolean;
  samples: string[];
};

export type ProposeMappingResult = {
  scope: string;
  file: string;
  source_system: string;
  columns: Count;
  values: Count;
  groups: ProposalGroup[];
  unclassified_columns: ColumnInfo[];
  unclassified_values: { column: string; value: string; rows: number }[];
  presets: { name: string; source: string; columns_used: number }[];
};

export type BuildMappingResult = {
  scope: string;
  name: string | null;
  saved: boolean;
  toml: string;
  columns_used: string[];
  pending: number;
  problems: string[];
  notes: string[];
  hierarchy: string[];
};

export type LoadResult = {
  committed: boolean;
  run_id: number | null;
  created: number;
  updated: number;
  unchanged: number;
  reinstated: number;
  skipped_other: number;
  under: string | null;
  linked: string | null;
  missing: { external_id: string; name: string; curie: string }[];
  problems: string[];
  notes: string[];
  locations: Count;
};

export type ColumnUse = {
  column: string;
  role: string;
  label: string;
  method: string;
  confidence: number;
};

export type Doubt = {
  column: string;
  role: string;
  label: string;
  confidence: number;
  note: string | null;
  samples: string[];
};

export type QuickLoadResult = {
  scope: string;
  file: string;
  source_system: string;
  under: string | null;
  kind: "sites" | "buildings" | "floors" | "rooms" | null;
  rows: number;
  preset: string | null;
  columns: ColumnUse[];
  unplaced: ColumnInfo[];
  doubts: Doubt[];
  all_columns: string[];
  missing_role: string | null;
  pending_groups: number;
  mapping: string | null;
  load: LoadResult | null;
  committed: boolean;
  problems: string[];
  notes: string[];
  summary: { statement: string; columns: string[]; unplaced: string[] };
};

export class ApiError extends Error {}

// Every /api route needs a session (0.5.6). A 401 anywhere means the session
// ended (signed out elsewhere, expired, role changed): the app shows sign-in.
export const SIGNED_OUT = "plenum:signed-out";
export function checkSignedIn(res: Response) {
  if (res.status === 401) window.dispatchEvent(new Event(SIGNED_OUT));
  // the proxy in front answers for a Plenum that is down
  if (res.status >= 502 && res.status <= 504) window.dispatchEvent(new Event(OFFLINE));
}

// Plenum cannot be reached (0.17.1): the network or VPN dropped, or the
// service is down. The app says so once, in a bar across the top, and asks
// `/api/ping` until it answers. That route needs no session and touches none,
// so asking never keeps anyone signed in.
export const OFFLINE = "plenum:offline";
export async function reachable(): Promise<boolean> {
  try {
    return (await fetch("/api/ping", { cache: "no-store" })).ok;
  } catch {
    return false;
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { headers: { "content-type": "application/json" }, ...init });
  } catch {
    window.dispatchEvent(new Event(OFFLINE)); // no answer at all
    throw new ApiError("Can't reach Plenum");
  }
  if (!res.ok) {
    if (path !== "/api/auth/login") checkSignedIn(res);
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not json */
    }
    throw new ApiError(String(detail));
  }
  return res.json() as Promise<T>;
}

const q = (params: Record<string, string | number | boolean | undefined | null>) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) u.set(k, String(v));
  const s = u.toString();
  return s ? `?${s}` : "";
};

const post = <T,>(path: string, body: unknown) =>
  call<T>(path, { method: "POST", body: JSON.stringify(body) });

export type Upload = { path: string; name: string; bytes: number };

// Diagnostics (0.24.0): how the install is keeping up. Admins only.
export type DiagWarning = { id: string; text: string };
export type DiagRow = { label: string; text: string; warn: boolean };
// unit: "%" | "bytes" | "seconds" | "count"; points are [time, value]
export type DiagChart = { label: string; unit: string; points: [string, number][]; line: number | null; top: number | null };
export type DiagTable = { columns: string[]; rows: string[][] };
export type DiagBlock = { title: string | null; rows: DiagRow[]; chart: DiagChart | null; table: DiagTable | null; note: string | null };
export type DiagGroup = { title: string | null; note: string | null; warn: boolean; blocks: DiagBlock[] };
export type DiagSection = { id: string; title: string; note: string | null; groups: DiagGroup[] };
export type DiagLine = { key: string; label: string; value: number; default: number; unit: string };
export type DiagView = "recent" | "long";
export type Diagnostics = {
  version: string;
  view: DiagView;
  at: string;
  collected_at: string | null;
  warnings: DiagWarning[];
  lines: DiagLine[];
  sections: DiagSection[];
  size: [string, number][]; // long view: the number of points, each week
};
export const diagnosticsApi = {
  read: (view: DiagView) => call<Diagnostics>(`/api/diagnostics?view=${view}`),
  warnings: () => call<{ warnings: DiagWarning[] }>("/api/diagnostics/warnings"),
  setLine: (key: string, value: number | null) =>
    call<{ ok: boolean; key: string; value: number | null; problems: string[] }>(`/api/diagnostics/lines/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify({ value }),
    }),
};

export const api = {
  upload: async (f: File): Promise<Upload> => {
    const body = new FormData();
    body.append("file", f);
    const res = await fetch("/api/upload", { method: "POST", body });
    checkSignedIn(res);
    if (!res.ok) throw new ApiError((await res.json().catch(() => ({}))).detail ?? res.statusText);
    return res.json();
  },
  uploads: () => call<{ dir: string; files: Upload[] }>("/api/uploads"),
  status: () => call<StatusResult>("/api/status"),
  home: () => call<HomeResult>("/api/home"),
  // equipment=false: spaces and the points on them only (Spatial);
  // the equipment located there belongs to Mechanical's tree
  // `hidden`: hidden buildings (and the sites hidden with them) too
  tree: (root?: string, depth = 2, attributes = true, equipment = true, hidden = false) =>
    call<TreeResult>(`/api/tree${q({ root, depth, attributes, equipment, hidden })}`),
  completeness: (site?: string) => call<CompletenessResult>(`/api/completeness${q({ site })}`),
  // The Brick check, and its approved deviations (0.12.1)
  validateBrick: () => post<BrickCheckResult>("/api/validate-brick", {}),
  tooGeneral: (building?: string) => call<TooGeneralResult>(`/api/brick/too-general${q({ building })}`),
  movePoints: (moves: PointMove[], commit: boolean) =>
    post<MoveResult>("/api/points/move", { moves, commit }),
  setpointsToLink: (building?: string) =>
    call<SetpointsResult>(`/api/brick/setpoints${q({ building })}`),
  linkSetpoints: (pairs: SetpointPair[], commit: boolean) =>
    post<LinkManyResult>("/api/points/setpoints/link", { pairs, commit }),
  setpointLinks: (building?: string) =>
    call<SetpointLinksResult>(`/api/points/setpoints/links${q({ building })}`),
  unlinkSetpoint: (setpoint: string, commit: boolean) =>
    post<EditResult>("/api/points/setpoints/unlink", { setpoint, commit }),
  unlinkSetpoints: (setpoints: string[]) => post<UnlinkManyResult>("/api/points/setpoints/unlink-many", { setpoints, commit: true }),
  // Needs attention (0.45.4)
  needsAttention: (building?: string) => call<AttentionResult>(`/api/points/attention${q({ building })}`),
  leaveAsIs: (points: string[], leave: boolean) => post<LeaveResult>("/api/points/attention/leave", { points, leave, kind: "type", commit: true }),
  approveDeviations: (findings: BrickFinding[], reason: string) =>
    post<DeviationEdit>("/api/brick/deviations", {
      findings: findings.map((f) => ({
        subject: f.subject.id,
        path: f.path,
        object: f.object?.id ?? null,
        component: f.component,
      })),
      reason,
      commit: true,
    }),
  revokeDeviation: (id: string) =>
    post<DeviationEdit>(`/api/brick/deviations/${encodeURIComponent(id)}/revoke`, { commit: true }),
  // The Brick in use, and upgrading it (0.18.10): check a release file
  // against the model, then load the one that was checked
  brickRelease: () => call<BrickRelease>("/api/brick/release"),
  brickUpgradeCheck: async (f: File): Promise<BrickUpgradeResult> => {
    const body = new FormData();
    body.append("file", f);
    const res = await fetch("/api/brick/upgrade", { method: "POST", body });
    checkSignedIn(res);
    if (!res.ok) throw new ApiError((await res.json().catch(() => ({}))).detail ?? res.statusText);
    return res.json();
  },
  brickUpgradeLoad: (sha256: string) => post<BrickUpgradeResult>("/api/brick/upgrade/load", { sha256 }),
  brickUpgradeDiscard: () => post<BrickUpgradeResult>("/api/brick/upgrade/discard", {}),
  scopes: () => call<{ scopes: Scope[] }>("/api/scopes"),
  proposals: (scope: string, status = "pending") =>
    call<ProposalsResult>(`/api/proposals/${encodeURIComponent(scope)}${q({ status })}`),
  vocabulary: () => call<Vocabulary>("/api/vocabulary"),
  decide: (body: {
    decision: "accept" | "correct" | "reject";
    group_key?: string;
    ids?: number[];
    value?: Record<string, unknown>;
    scope?: string;
    by?: string;
    note?: string;
  }) => post<{ decision: string; decided: number; aliases_learned: number; ids: number[] }>("/api/decide", body),
  proposeMapping: (file: string, scope: string, source_system: string) =>
    post<ProposeMappingResult>("/api/propose-mapping", { file, scope, source_system }),
  propose: (body: {
    scope: string;
    kind: string;
    subject: Record<string, unknown>;
    proposed: Record<string, unknown>;
    evidence?: Record<string, unknown>;
  }) => post<{ id: number }>("/api/propose", body),
  buildMapping: (body: { scope: string; name?: string; source_system: string; file?: string; commit: boolean }) =>
    post<BuildMappingResult>("/api/build-mapping", body),
  loadLocations: (body: { file: string; mapping?: string; source?: string; commit: boolean }) =>
    post<LoadResult>("/api/load-locations", body),
  quickLoad: (body: {
    file: string;
    under?: string | null;
    source?: string;
    kind?: string | null;
    answers?: Record<string, { role: string; key?: string }>;
    scope?: string;
    commit: boolean;
  }) => post<QuickLoadResult>("/api/quick-load", body),
  edit: (body: EditIn) => post<EditResult>("/api/edit", body),
  bindEdit: (body: EditIn) => post<BindResult>("/api/edit", body),
  // count=false leaves samples_24h null: it is a count over a day of samples,
  // asked for afterwards by the one place that shows it (Settings, Nodes)
  nodes: (count = false) => call<{ nodes: AcqNode[] }>(`/api/nodes?count=${count}`),
  setNode: (code: string, body: { code: string; label?: string | null; host?: string | null }) =>
    call<WriteResult>(`/api/nodes/${code}`, { method: "PUT", body: JSON.stringify(body) }),
  registerNode: (body: { code: string; label?: string; host?: string }) =>
    post<WriteResult>("/api/nodes", body),
  connections: (node?: string, group?: string) =>
    call<{ connections: Connection[] }>(`/api/connections${q({ node, group })}`),
  addConnection: (body: {
    node: string;
    kind: string;
    label: string;
    address: string;
    device_path: string;
    device_instance?: number | null;
    group?: string | null;
    tuning?: string | null;
    vendor?: string | null;
    model?: string | null;
  }) => post<WriteResult>("/api/connections", body),
  setConnection: (
    id: string,
    body: {
      credential?: string | null; // a credential name; "" detaches
      tuning?: string | null;
      enabled?: boolean | null;
      group?: string | null;
      label?: string | null;
      address?: string | null;
      device_instance?: number | null;
      vendor?: string | null;
      model?: string | null;
      notes?: string | null;
    },
  ) => call<WriteResult>(`/api/connections/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  tuning: (kind?: string) => call<{ profiles: TuningProfile[] }>(`/api/tuning${q({ kind })}`),
  addTuning: (body: { kind: string; name: string; interval_s: number; use_cov?: boolean; config?: Record<string, unknown> }) =>
    post<WriteResult>("/api/tuning", body),
  setTuning: (id: string, body: { name?: string; interval_s?: number; use_cov?: boolean; config?: Record<string, unknown> }) =>
    call<WriteResult>(`/api/tuning/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  removeTuning: (id: string) => call<WriteResult>(`/api/tuning/${id}`, { method: "DELETE" }),
  assignTuning: (connections: string[], profile: string) =>
    post<WriteResult>("/api/tuning/assign", { connections, profile }),
  importDevices: (body: {
    node: string;
    file: string;
    prefix: string;
    tuning?: string | null;
    routers?: Record<string, string> | null;
    columns?: Record<string, string> | null;
    commit: boolean;
  }) => post<ImportConnectionsResult>("/api/connections/import", body),
  removeConnection: (id: string) => call<WriteResult>(`/api/connections/${id}`, { method: "DELETE" }),
  learnedPoints: (id: string) => call<{ connection: string; points: LearnedPoint[] }>(`/api/connections/${id}/points`),
  learn: (id: string, body: { local_address?: string | null; timeout_s?: number } = {}) =>
    post<LearnResult>(`/api/connections/${id}/learn`, body),
  units: (q = "", limit = 12) =>
    call<{ query: string | null; total: number; units: Unit[] }>(
      `/api/units?limit=${limit}` + (q ? `&q=${encodeURIComponent(q)}` : ""),
    ),
  mapUnit: (raw: string, unit: string) => post<MapUnitResult>("/api/units/map", { raw, unit }),
  modbusPoints: (id: string, live = false) =>
    call<{ connection: string; address: string; live: boolean; points: ModbusPoint[]; problems: string[] }>(
      `/api/connections/${id}/modbus/points${live ? "?live=true" : ""}`,
    ),
  setModbusPoint: (
    id: string,
    body: ModbusParams & { name: string; unit: string | null; writable: boolean; point?: string | null },
  ) => post<WriteResult>(`/api/connections/${id}/modbus/points`, body),
  removeModbusPoint: (id: string, point: string) =>
    call<WriteResult>(`/api/connections/${id}/modbus/points/${point}`, { method: "DELETE" }),
  modbusTemplates: (template?: string) =>
    call<{ templates: ModbusTemplate[]; problems: string[] }>(
      "/api/modbus/templates" + (template ? `?template=${encodeURIComponent(template)}` : ""),
    ),
  saveModbusTemplate: (body: { connection: string; name: string; description?: string | null; replace?: boolean }) =>
    post<WriteResult>("/api/modbus/templates", body),
  applyModbusTemplate: (template: string, connections: string[]) =>
    post<ApplyTemplateResult>(`/api/modbus/templates/${template}/apply`, { connections }),
  removeModbusTemplate: (template: string) =>
    call<WriteResult>(`/api/modbus/templates/${template}`, { method: "DELETE" }),
  modbusRead: (id: string, body: ModbusParams) => post<ModbusReadResult>(`/api/connections/${id}/modbus/read`, body),
  ping: (connections: string[], timeout_s?: number) =>
    post<PingResult>("/api/connections/ping", { connections, ...(timeout_s ? { timeout_s } : {}) }),
  exportConfig: (code: string, timezone?: string | null) =>
    post<ConfigExportResult>(`/api/nodes/${encodeURIComponent(code)}/export-config`, { timezone }),
  removed: () =>
    call<{ removed: { id: string; name: string; curie: string; external_id: string | null }[] }>(
      "/api/removed",
    ),
  hidden: () =>
    call<{
      hidden: { id: string; name: string; curie: string; external_id: string | null }[];
      sites: { id: string; name: string; curie: string }[];
    }>("/api/hidden"),
  // help: the text the agent answers from too; no topic lists what there is
  help: (topic?: string) =>
    call<{ topics: { topic: string; title: string }[]; topic: string | null; title: string | null; text: string | null }>(
      "/api/help" + (topic ? `/${encodeURIComponent(topic)}` : ""),
    ),
  // Mechanical (0.8.0): equipment, its parts, and what feeds what
  // with the points of each equipment and space: the tree lists them
  mechanical: (under?: string | null) =>
    call<MechanicalResult>("/api/mechanical?points=true" + (under ? `&under=${encodeURIComponent(under)}` : "")),
  // the same without points: for picking an equipment or a loop from a list
  mechanicalList: (under: string) => call<MechanicalResult>(`/api/mechanical?under=${encodeURIComponent(under)}`),
  brickClasses: (kind: ClassKind = "Equipment", q = "", limit = 40, under?: string) =>
    // nothing matched (0.45.0): `suggestions` are the nearest classes, `message` says so
    call<{ kind: string; classes: ClassOption[]; loaded: boolean; suggestions?: ClassOption[]; message?: string | null }>(
      `/api/brick-classes?kind=${kind}&limit=${limit}` +
        (q ? `&q=${encodeURIComponent(q)}` : "") +
        (under ? `&under=${encodeURIComponent(under)}` : ""),
    ),
  suggestPointNames: (target: string, points: string[]) =>
    post<{ target: Sample | null; points: PointToName[]; taken: string[] }>(
      "/api/points/suggest",
      { target, points },
    ),
  bindPoints: (target: string, points: { point: string; brick_class: string; qualifier: string | null }[]) =>
    post<BindResult>("/api/points/bind", { target, points, commit: true }),
  setPointLocation: (point: string, located_in: string | null) =>
    call<EditResult>(`/api/points/${point}/location`, {
      method: "PUT",
      body: JSON.stringify({ located_in, commit: true }),
    }),
  // what a point already has: only what is given changes. unit "" = the device's again
  setPoint: (point: string, body: { brick_class?: string; qualifier?: string; unit?: string; totalized?: boolean | "default" }) =>
    call<EditResult>(`/api/points/${point}`, { method: "PUT", body: JSON.stringify({ ...body, commit: true }) }),
  // Data integration (0.21.0): every point of a building, the same class or
  // unit for several, and how a point's number is made from what its device sends
  points: (building?: string | null, missing?: "unit" | null) =>
    call<PointsResult>(
      "/api/points?" +
        new URLSearchParams({ ...(building ? { building } : {}), ...(missing ? { missing } : {}) }).toString(),
    ),
  setPoints: (points: string[], body: { brick_class?: string; unit?: string; no_unit?: boolean }) =>
    post<SetPointsResult>("/api/points/set", { points, ...body, commit: true }),
  // commit false: what the point's latest sample would read (before.reads, after.reads)
  adjustPoint: (
    point: string,
    body: { multiply?: number; divide?: number; add?: number; convert_from?: string; convert_to?: string },
    commit: boolean,
  ) => call<EditResult>(`/api/points/${point}/adjust`, { method: "PUT", body: JSON.stringify({ ...body, commit }) }),
  // Trends (0.22.0): points over time, read from the data foundation
  trend: (points: string[], start: string, end: string, interval: string, tz: string) =>
    call<TrendResult>(
      `/api/trends?points=${points.join(",")}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}` +
        `&interval=${interval}&tz=${encodeURIComponent(tz)}`,
    ),
  trendPoints: (under?: string | null) =>
    call<{ meter_points: MechPoint[]; stored: string[]; problems: string[] }>(
      "/api/trends/points" + (under ? `?under=${encodeURIComponent(under)}` : ""),
    ),
  virtualPoints: (building?: string | null) =>
    call<{ points: VirtualPoint[]; problems: string[] }>("/api/virtual-points" + (building ? `?building=${building}` : "")),
  virtualProposals: (building?: string | null) =>
    call<{ proposals: VirtualProposal[]; notes: string[] }>("/api/virtual-points/proposals" + (building ? `?building=${building}` : "")),
  checkVirtual: (ask: VirtualAsk) => post<VirtualCheck>("/api/virtual-points/check", ask),
  virtualMeter: (owner: string, brickClass?: string | null) =>
    call<VirtualMeter>("/api/virtual-points/meter?" + new URLSearchParams({ owner, ...(brickClass ? { brick_class: brickClass } : {}) }).toString()),
  virtualRef: (owner: string, point: string) => call<{ ref: string }>("/api/virtual-points/ref?" + new URLSearchParams({ owner, point }).toString()),
  previewVirtual: (ask: VirtualAsk) => post<VirtualPreview>("/api/virtual-points/preview", ask),
  makeVirtual: (body: VirtualBody & { owner: string }) => post<EditResult>("/api/virtual-points", { ...body, commit: true }),
  setVirtual: (point: string, body: VirtualBody) =>
    call<EditResult>(`/api/virtual-points/${point}`, { method: "PUT", body: JSON.stringify({ ...body, commit: true }) }),
  detachVirtual: (point: string) => post<TemplateResult>(`/api/virtual-points/${point}/detach`, { commit: true }),
  virtualTemplates: () => call<{ templates: VirtualTemplate[]; problems: string[] }>("/api/virtual-templates"),
  checkTemplate: (ask: { for_class: string; formula: string; point_name?: string; template?: string | null }) =>
    post<TemplateCheck>("/api/virtual-templates/check", ask),
  // what a template's formula can name on a kind of equipment (0.25.1)
  templatePoints: (for_class: string) => call<TemplatePoints>(`/api/virtual-templates/points?for_class=${encodeURIComponent(for_class)}`),
  makeTemplate: (body: TemplateBody, commit = true) => post<TemplateResult>("/api/virtual-templates", { ...body, commit }),
  setTemplate: (template: string, body: TemplateBody, commit = true) =>
    call<TemplateResult>(`/api/virtual-templates/${template}`, { method: "PUT", body: JSON.stringify({ ...body, commit }) }),
  applyTemplate: (template: string, ask: { building?: string | null; only?: string[]; commit: boolean }) =>
    post<TemplateResult>(`/api/virtual-templates/${template}/apply`, ask),
  removeTemplate: (template: string, remove_points: boolean) =>
    post<TemplateResult>(`/api/virtual-templates/${template}/remove`, { remove_points, commit: true }),
  removeVirtual: (point: string) => post<EditResult>(`/api/virtual-points/${point}/remove`, { commit: true }),
  pointHistory: (point: string) => call<PointHistory>(`/api/points/${point}/history`),
  // commit false: how many samples it would rewrite
  correctPointHistory: (point: string, since: string | null, commit: boolean) =>
    post<PointHistoryChange>(`/api/points/${point}/history/correct`, { since, commit }),
  undoPointHistory: (correction: string) =>
    post<PointHistoryChange>(`/api/points/history/${correction}/undo`, { commit: true }),
  addPointClass: (label: string, parent: string) =>
    post<EditResult>("/api/point-classes", { label, parent, commit: true }),
  // a loop or a system (0.8.1): what equipment is fed with, Brick's way
  addCollection: (body: {
    name: string;
    brick_class: string;
    part_of?: string | null;
    located_in?: string | null;
  }) => post<EditResult>("/api/mechanical/collections", body),
  addEquipment: (body: {
    name: string;
    brick_class: string;
    part_of?: string | null;
    fed_by?: string | null;
    located_in?: string | null;
    on?: string[]; // the loops it is on
    metered_only?: boolean; // what only a meter measures: made in Utilities
  }) => post<EditResult>("/api/mechanical/equipment", body),
  setEquipment: (
    id: string,
    body: { brick_class?: string; located_in?: string; clear_location?: boolean },
  ) => call<EditResult>(`/api/mechanical/equipment/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  // Utilities (0.11.0): meters, what is under them, what they measure
  utilities: (under?: string | null) => call<UtilitiesResult>("/api/utilities" + (under ? `?under=${encodeURIComponent(under)}` : "")),
  meterLink: (meter: string, predicate: "hasSubMeter" | "meters", object: string, remove = false) =>
    post<EditResult>("/api/utilities/links", { meter, predicate, object, remove }),
  // a second meter like this one: same kind, place, parent and what it measures
  duplicateMeter: (meter: string) => post<EditResult>(`/api/utilities/meters/${meter}/duplicate`, {}),
  setMeterIdentifier: (meter: string, body: { meter_id?: string; account?: string }) =>
    call<EditResult>(`/api/utilities/meters/${meter}/identifiers`, { method: "PUT", body: JSON.stringify(body) }),
  setMeterVirtual: (meter: string, virtual: boolean) =>
    call<EditResult>(`/api/utilities/meters/${meter}/virtual`, { method: "PUT", body: JSON.stringify({ virtual }) }),
  // it measures what the site produces, such as solar, and not what it uses (0.49.1)
  setMeterGeneration: (meter: string, generation: boolean) =>
    call<EditResult>(`/api/utilities/meters/${meter}/generation`, { method: "PUT", body: JSON.stringify({ generation }) }),
  // the facts a class is expected to have (an equipment's: maker, model, asset tag, control)
  attributeDefs: (curie: string) => call<{ defs: AttributeDef[] }>(`/api/attribute-defs${q({ curie })}`),
  // every fact the site defined for itself, by class (0.45.0)
  siteFacts: () => call<{ facts: SiteFact[] }>("/api/site-facts"),
  // an equipment's record id where its history is today; "" takes it off
  setHistorianId: (equipment: string, value: string) =>
    call<EditResult>(`/api/equipment/${equipment}/historian-id`, { method: "PUT", body: JSON.stringify({ value }) }),
  // an equipment type Brick does not have, under the class it is a kind of
  addEquipmentClass: (label: string, parent: string) => post<EditResult>("/api/equipment-classes", { label, parent }),
  // where the boxes of one picture were put (0.10.0); empty positions resets it
  diagramPositions: (view: string) =>
    call<{ view: string; positions: Record<string, [number, number]> }>(`/api/diagram/positions?view=${encodeURIComponent(view)}`),
  saveDiagramPositions: (view: string, positions: Record<string, [number, number]>) =>
    call<{ view: string; positions: Record<string, [number, number]>; problems: string[] }>("/api/diagram/positions", {
      method: "PUT",
      body: JSON.stringify({ view, positions }),
    }),
  // a zone from a supply box and its exhaust partner: it takes over their rooms
  addZone: (body: { name?: string | null; supply: string[]; exhaust: string[] }) =>
    post<EditResult>("/api/mechanical/zones", body),
  // the boxes get their rooms back: no link is lost
  removeZone: (id: string) => call<EditResult>(`/api/mechanical/zones/${id}`, { method: "DELETE" }),
  link: (subject: string, object: string, predicate: "feeds" | "hasPart" = "feeds", remove = false) =>
    post<EditResult>("/api/mechanical/links", { subject, object, predicate, remove }),
  // join a loop to the loop that supplies it, across equipment put on both (0.43.0)
  // `direction` (0.45.0) states which way the water goes; left out, it is worked out
  connectLoops: (loop: string, supplied_by: string, via: string[], direction?: LoopDirection | null) =>
    post<EditResult>("/api/mechanical/connect-loops", { loop, supplied_by, via, direction: direction ?? null }),
  // take an equipment out of service, or put it back, from a day (0.45.0); a dry run unless commit
  setService: (target: string, status: "in_service" | "out_of_service", date: string | null, note: string | null, include_parts: boolean, commit: boolean) =>
    post<ServiceResult>("/api/mechanical/service", { target, status, date, note, include_parts, commit }),
  // which way the water goes between two joined loops; null: worked out again (0.45.0)
  setLoopDirection: (loop: string, other: string, direction: LoopDirection | null) =>
    post<EditResult>("/api/mechanical/loop-direction", { loop, other, direction }),
  // what flows along `subject feeds object`; null takes it away
  setMedium: (subject: string, object: string, medium: string | null) =>
    post<EditResult>("/api/mechanical/medium", { subject, object, medium }),
  s223: () => call<S223State>("/api/s223"),
  s223Mediums: () => call<{ release: string; mediums: S223Medium[] }>("/api/s223/mediums"),
  s223Check: (building: string) => post<S223Check>("/api/s223/check", { building }),
  s223Crosswalk: () => call<{ release: string; rows: S223CrosswalkRow[]; without: number }>("/api/s223/crosswalk"),
  // a project's 223 model read into one building (0.39.0): a dry run unless commit.
  // No file: the sample that comes with Plenum (the demo building's air system)
  s223Import: async (building: string, f: File | null, commit: boolean, check: boolean): Promise<S223Import> => {
    const body = new FormData();
    if (f) body.append("file", f);
    const q = new URLSearchParams({ building, commit: String(commit), check: String(check), sample: String(!f) });
    const res = await fetch(`/api/s223/import?${q}`, { method: "POST", body });
    checkSignedIn(res);
    if (!res.ok) throw new ApiError((await res.json().catch(() => ({}))).detail ?? res.statusText);
    return res.json();
  },
  s223Imports: () => call<{ imports: S223Import[] }>("/api/s223/imports"),
  s223ImportRemove: (id: string, commit: boolean) =>
    post<S223ImportRemoved>(`/api/s223/imports/${id}/remove?commit=${commit}`, {}),
  s223Connections: (equipment: string) =>
    call<S223Connections>(`/api/s223/connections?equipment=${encodeURIComponent(equipment)}`),
  // read a 223 release file and say what it changes; commit loads it. No file: the packaged copy
  s223Load: async (f: File | null, commit: boolean): Promise<S223LoadResult> => {
    const body = new FormData();
    if (f) body.append("file", f);
    const res = await fetch(`/api/s223/release?commit=${commit}`, { method: "POST", body });
    checkSignedIn(res);
    if (!res.ok) throw new ApiError((await res.json().catch(() => ({}))).detail ?? res.statusText);
    return res.json();
  },
};

// --- Mechanical ----------------------------------------------------------

// The other end of a link: enough to show it and jump to it.
export type MechRef = {
  id: string;
  name: string;
  curie: string;
  kind: "equipment" | "location" | "collection";
  label: string; // the class in words: "Chiller Plant"
  code?: string | null; // on a `building`: its short code, put in front of names where buildings mix (0.45.0)
  // on a feeds link: what flows along it, where someone recorded it (0.36.0)
  medium?: string | null; // the ASHRAE 223 name: Fluid-Air
  medium_label?: string | null; // Air
};

// --- ASHRAE 223 beside Brick (0.36.0) --------------------------------------

// A 223 file read into a building (0.39.0), or the dry run of reading it.
export type S223ImportSummary = {
  statements: number;
  made: Record<string, number>;
  matched: Record<string, number>;
  ports: number;
  connections: number;
  junctions: number;
  domain_spaces: number;
  feeds: number;
  feeds_already: number;
  loops: number;
  kept: number;
  skipped: string[];
};
export type S223Import = {
  ok: boolean;
  committed: boolean;
  import_id: string | null;
  building_id: string | null;
  building: string | null;
  source: string | null;
  loaded_at: string | null;
  loaded_by: string | null;
  summary: S223ImportSummary | Record<string, never>;
  check: { broken: number; missing: number; warnings: number; groups: S223Group[] } | null;
  problems: string[];
  notes: string[];
};
export type S223ImportRemoved = {
  ok: boolean;
  committed: boolean;
  source: string | null;
  building: string | null;
  removed: Record<string, number>;
  left: string[];
  problems: string[];
};
// One equipment's inlets and outlets, as a 223 file gave them.
export type S223End = { point: string; direction: string; name: string | null; id: string | null; kind: string };
export type S223Port = {
  id: string;
  name: string;
  direction: "in" | "out" | "both";
  medium: string | null;
  medium_label: string | null;
  class: string;
  connection: { id: string; name: string; class: string | null } | null;
  ends: S223End[];
};
export type S223Connections = { id: string | null; name: string | null; points: S223Port[]; problems: string[] };

export type S223Medium = { id: string; label: string; definition: string | null; kind_of: string | null; common: boolean };
export type S223Release = {
  release: string; // in words
  packaged: boolean;
  version: string;
  source: string;
  sha256: string;
  loaded_at: string | null;
  loaded_by: string | null;
  previous: string | null;
  classes: number;
  by_family: Record<string, number>;
  crosswalk: number;
  own: number;
  validator: boolean; // the 223 check can run on this host
};
export type S223Group = {
  kind: "broken" | "missing";
  severity: "violation" | "warning" | "info";
  message: string;
  count: number;
  examples: { id: string; name: string }[];
};
export type S223Check = {
  building_id: string;
  building: string;
  ran: boolean;
  checked_at: string | null;
  checked_by: string | null;
  release: string;
  statements: number;
  seconds: number;
  typed: number;
  untyped: number;
  broken: number;
  missing: number;
  warnings: number;
  info: number;
  groups: S223Group[];
  stale: boolean;
  problems: string[];
  ok: boolean;
};
export type S223State = { release: S223Release; buildings: S223Check[] };
export type S223LoadSummary = {
  release: string;
  was: string;
  sha256: string;
  classes: number;
  added: string[];
  removed: string[];
  mediums_in_use_removed: { medium: string; links: number }[];
  classes_in_use_removed: { brick: string; s223: string; own: boolean }[];
};
export type S223LoadResult = { ok: boolean; committed: boolean; summary: S223LoadSummary | null; problems: string[]; notes: string[] };
export type S223CrosswalkRow = {
  brick: string;
  label: string;
  kind: string;
  entities: number;
  s223: string | null;
  s223_label: string | null;
  via: string | null;
  own: boolean;
  note: string | null;
};

export type ClassKind = "Equipment" | "Point" | "Location" | "Collection";

// A loop (the equipment on one circuit) or a system (what loops belong to).
export type MechCollection = {
  id: string;
  name: string;
  curie: string;
  label: string;
  is_loop: boolean;
  located_in: MechRef | null;
  building: MechRef | null;
  part_of: MechRef | null; // a loop's system
  loops: MechRef[]; // a system's loops
  members: MechRef[]; // the equipment on a loop
  carries: Medium | null; // a loop's medium, from its Brick class: the colour the diagram draws it in
  // district loops (0.43.0): worked out from the equipment both loops share
  supplied_by?: LoopJoin[];
  supplies?: LoopJoin[];
  // 0.45.0: its members are in several buildings, and their names so shown
  spans?: boolean;
  member_names?: string[];
  // 0.45.0: the members its diagram draws on the source side: what makes its
  // water, and the equipment it takes water across from a supplying loop
  sources?: string[];
};
// Two loops joined by equipment on both (a heat exchanger, entry pumps)
// `stated` (0.45.0): a person said which way the water goes, not worked out;
// `both`: it goes both ways (a building with its own plant that feeds the
// campus loop and takes from it)
export type LoopDirection = "supplied_by" | "supplies" | "both";
export type LoopJoin = { loop: MechRef; via: MechRef[]; stated?: boolean; both?: boolean };

export type MechEquipment = {
  id: string;
  name: string;
  curie: string;
  label: string;
  located_in: MechRef | null; // where it physically is — not what it serves
  building: MechRef | null; // the building that is, or is in: tells two VAV-101s apart
  part_of: MechRef | null;
  parts: MechRef[];
  feeds: MechRef[]; // equipment first, then locations
  fed_by: MechRef[]; // equipment, or a space (an exhaust box is fed by its room)
  loops: MechRef[]; // the loops it is on: what it is fed with
  points: number;
  historian_id: string | null; // its record id in the system that holds its history today
  aliases?: string[]; // the other names it goes by (0.14.6)
  attributes?: Record<string, EquipmentFact>; // the facts on it, by key (0.17.9)
  edge?: boolean; // in another building, reached by this one's links: shown, not walked past (0.43.0)
  // in service or not (0.45.0): out of service, its points are not read; the day it changed
  in_service?: boolean;
  service_changed_on?: string | null;
  service_note?: string | null;
};
// An equipment taken out of service or put back (0.45.0): what changes, parts included
export type ServiceResult = EditResult & {
  changes: { id: string; name: string; curie: string; part: boolean; points: number }[];
  unchanged: string[];
};
// A fact on an equipment (0.17.9): its maker, model, asset tag, how it is
// controlled. `source` is whose value is in force: "operator", or the system
// or document a table of equipment was said to come from.
export type EquipmentFact = { value: unknown; unit: string | null; source: string };
// An HVAC zone (0.12.0): Brick's and REC's. The supply boxes feed it, it feeds
// the exhaust boxes, and it holds the rooms — once, for both sides.
export type MechZone = {
  id: string;
  name: string;
  curie: string;
  label: string;
  located_in: MechRef | null; // its floor; the building, when its rooms span floors
  building: MechRef | null;
  supply: MechRef[];
  exhaust: MechRef[];
  rooms: MechRef[];
};
export type Medium = "chilled_water" | "hot_water" | "condenser_water" | "air";

// Utilities (0.11.0)
export type Meter = {
  id: string;
  name: string;
  curie: string;
  label: string;
  utility: string; // the utility-level Brick class, by local name; "" when the class does not say
  utility_label: string;
  located_in: MechRef | null;
  building: MechRef | null;
  submeter_of: MechRef | null;
  submeters: MechRef[];
  meters: MechRef[]; // what it measures: buildings, spaces, equipment, loops and systems
  virtual: boolean;
  generation: boolean; // measures what the site produces, such as solar, not what it uses (0.49.1)
  building_meter: boolean; // typed as a Building … Meter: read for the building's total
  meter_id: string | null;
  account: string | null;
  account_shared_with: MechRef[]; // the other meters on the same utility account
  historian_id: string | null;
  points: number;
  aliases?: string[]; // the other names it goes by (0.14.6)
};
export type UtilitiesResult = {
  scope: MechRef | null;
  meters: Meter[];
  utilities: { key: string; label: string; meters: number }[];
  measured: MechRef[]; // what the meters shown measure, each once
  custom: CustomItem[]; // what only a meter knows, measured or not
  totals: UtilityTotal[]; // each building's total per utility, as it would be published
};
// How a building's total for one utility stands (0.14.3). Several counted
// meters are added together; a note says so in words.
export type UtilityTotal = {
  building: MechRef;
  utility: string;
  utility_label: string;
  status: "total" | "shared";
  counted: MechRef[];
  not_counted: MechRef[];
  note: string | null;
};
// What a meter measures that Mechanical does not build (0.11.8): an
// MRI, a transformer, a breaker panel. Equipment, made and listed here.
export type CustomItem = {
  id: string;
  name: string;
  curie: string;
  label: string;
  located_in: MechRef | null;
  building: MechRef | null;
  historian_id: string | null;
  metered_by: MechRef[]; // none: not measured yet
  aliases?: string[]; // the other names it goes by (0.14.6)
};

// a model point as the mechanical tree lists it, under its owner (0.8.6)
export type MechPoint = {
  id: string;
  name: string;
  curie: string;
  label: string;
  owner: string;
  owner_kind: "equipment" | "location" | "collection";
  source_name: string | null;
  connection: string | null;
  unit: string | null;
  located_in: MechRef | null;
};

export type MechanicalResult = {
  scope: MechRef | null;
  equipment: MechEquipment[];
  roots: string[]; // where a top-down tree starts
  collections: MechCollection[]; // systems, then loops
  zones: MechZone[]; // the HVAC zones, by name
  points: MechPoint[]; // of that equipment, and the ones spaces own
};

export type ClassOption = { curie: string; label: string; parent: string | null; own?: boolean };
// a learned point about to be named (0.8.4): what the device calls it, and the
// name remembered for that, if one was given before
export type PointToName = {
  id: string;
  device_name: string;
  connection: string;
  kind: string | null;
  unit: string | null;
  bound_to: string | null;
  suggestion: ClassOption | null;
  object: string | null; // the object on the device, short: AV1, BI3
};

// --- agent panel ------------------------------------------------------------

export type AgentConfig = {
  provider: string;
  model: string;
  base_url: string | null;
  region: string | null;
  max_tools?: number | null;
  configured: boolean;
  reason: string;
};

// One choice on Settings > Model connection. `chat` providers share an API key
// field; `base_url` is the address used when the Base URL field is left blank.
export type ModelProvider = { value: string; label: string; base_url: string | null; chat: boolean };

export type AgentEvent =
  | { type: "conversation"; id: string }
  | { type: "text"; text: string }
  | { type: "tool_use"; name: string; input: Record<string, unknown> }
  | { type: "tool_result"; name: string; ok: boolean; preview: string }
  | { type: "done"; stop: string }
  | { type: "error"; text: string };

export const agentApi = {
  config: () => call<AgentConfig>("/api/agent/config"),
  // Streams server-sent events; `onEvent` is called for each one.
  chat: async (
    conversationId: string | null,
    message: string,
    onEvent: (e: AgentEvent) => void,
    context?: Record<string, string | undefined>,
    extra?: { allow_commit?: boolean; files?: string[] },
  ) => {
    await streamEvents("/api/agent/chat", { conversation_id: conversationId, message, context, ...extra }, onEvent);
  },
};

// POST `body` to `path` and call `onEvent` for each server-sent event that
// comes back (the agent panel, and Ask).
async function streamEvents<E>(path: string, body: unknown, onEvent: (e: E) => void) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  checkSignedIn(res);
  if (!res.ok || !res.body) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not json */
    }
    throw new ApiError(String(detail));
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i);
      buf = buf.slice(i + 2);
      for (const line of chunk.split("\n")) if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)) as E);
    }
  }
}

// Ask (0.46.0): questions answered from the data foundation. Mirrors
// /api/ask/status and the events of /api/ask/chat.
export type AskStatus = {
  model: AgentConfig;
  store: { configured: boolean; database: string };
  samples: string[];
  limits: { max_seconds: number; max_rows: number; max_rows_to_read: number };
};
export type AskCell = string | number | boolean | null | AskCell[] | { [k: string]: AskCell };
export type AskEvent =
  | { type: "conversation"; id: string }
  | { type: "text"; text: string }
  | { type: "tool_use"; name: string; input: Record<string, unknown> }
  | {
      type: "tool_result";
      name: string;
      ok: boolean;
      preview: string;
      query?: string;
      columns?: string[];
      types?: string[];
      rows?: AskCell[][];
      truncated?: boolean;
      rows_read?: number;
      elapsed_ms?: number;
      problems?: string[];
    }
  | { type: "done"; stop: string }
  | { type: "error"; text: string };

export const askApi = {
  status: () => call<AskStatus>("/api/ask/status"),
  chat: (conversationId: string | null, message: string, onEvent: (e: AskEvent) => void) =>
    streamEvents<AskEvent>("/api/ask/chat", { conversation_id: conversationId, message }, onEvent),
};

// Pages listen for this to refetch after the agent (or another tab) wrote.
// Home's "ask the agent" box hands its text to the agent panel (0.17.5)
export const ASK_AGENT = "plenum:ask-agent";

// The home page (0.17.5): mirrors plenum.ops.home
export type HomeBuilding = {
  id: string;
  name: string;
  code: string | null;
  site: string | null;
  hidden: boolean;
  spatial: number;
  mechanical: number;
  utilities: number;
  points: number;
  bound: number;
  devices: number;
  devices_failing: number;
  last_sample_at: string | null;
  sampling: boolean;
  synced: number;
  sync_sources: number;
  synced_at: string | null;
  syncing: boolean;
  published: "never" | "unpublished" | "changed" | "current";
  published_at: string | null;
};
export type HomeAttention = {
  about: "model" | "point data";
  count: number;
  text: string;
  detail: string | null;
  page: string | null;
  blocking: boolean;
};
export type HomeResult = {
  owner: string | null;
  version: string;
  totals: {
    sites: number;
    buildings: number;
    spatial: number;
    mechanical: number;
    utilities: number;
    points: number;
    bound: number;
    devices: number;
    sync_sources: number;
  };
  buildings: HomeBuilding[];
  attention: HomeAttention[];
  nodes: { code: string; label: string; devices: number; bound_points: number; last_sample_at: string | null; sampling: boolean }[];
  store_configured: boolean;
  migrations_pending: number;
};

export const CHANGED = "plenum:changed";
export const notifyChanged = () => window.dispatchEvent(new Event(CHANGED));

// --- settings ----------------------------------------------------------------

export type SettingField = {
  key: string;
  secret: boolean;
  source: "server" | "app" | null;
  value: string | null;
  length: number;
};

export type Owner = { owner_name: string | null };

export type Role = "admin" | "operator" | "viewer";
export type Me = { username: string; role: Role; idle_hours?: number }; // idle_hours: signed out after this long without activity
export type AppUser = {
  username: string;
  display_name: string | null;
  role: Role;
  created_at: string;
  last_login_at: string | null;
  disabled: boolean;
  sessions: number;
};
export type UserWrite = { action: string; username: string; committed: boolean; problems: string[] };

export const authApi = {
  me: () => call<Me>("/api/auth/me"),
  login: (username: string, password: string) => post<Me>("/api/auth/login", { username, password }),
  logout: () => post<{ ok: boolean }>("/api/auth/logout", {}),
  changePassword: (current_password: string, new_password: string) =>
    post<UserWrite>("/api/auth/password", { current_password, new_password }),
};

// Access tokens (0.13.0): the sign-in for the MCP endpoint over HTTP (/mcp).
export type AccessToken = {
  id: string;
  username: string;
  name: string;
  prefix: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  active: boolean;
};
export type TokenWrite = {
  ok: boolean;
  committed: boolean;
  token: AccessToken | null;
  secret: string | null; // the token itself: only in the answer that made it
  problems: string[];
};
// For someone connecting a client (0.17.3): can the host's certificate
// authority be downloaded, and why were recent connections refused.
export type Refusal = { at: string; ip: string | null; reason: string };
export type ConnectInfo = { ca: boolean; refused: Refusal[] };

export const tokensApi = {
  connect: () => call<ConnectInfo>("/api/auth/connect"),
  list: (everyone = false) =>
    call<{ tokens: AccessToken[] }>(`/api/auth/tokens${everyone ? "?everyone=true" : ""}`),
  create: (name: string, days: number) => post<TokenWrite>("/api/auth/tokens", { name, days }),
  revoke: (id: string) => post<TokenWrite>(`/api/auth/tokens/${encodeURIComponent(id)}/revoke`, {}),
};

export const usersApi = {
  list: () => call<{ users: AppUser[] }>("/api/users"),
  add: (body: { username: string; password: string; role: Role; display_name?: string }) =>
    post<UserWrite>("/api/users", body),
  update: (username: string, body: { role?: Role; disabled?: boolean; password?: string }) =>
    call<UserWrite>(`/api/users/${encodeURIComponent(username)}`, { method: "PUT", body: JSON.stringify(body) }),
  endSessions: (username: string) =>
    call<UserWrite>(`/api/users/${encodeURIComponent(username)}/sessions`, { method: "DELETE" }),
};

// The credential store (decisions 2026-11-09). Write-only: no call returns a
// secret. Node tokens are issued on the host (`plenum node token`), never here.
export type StoredCredential = {
  name: string;
  kind: "login" | "token" | "certificate";
  username: string | null;
  description: string | null;
  set_by: string | null;
  updated_at: string | null;
  used_by: number;
  nodes: string[];
  last_used_at: string | null;
  source_kind: string; // the kind of data source it logs in to
  ref: string;
};
export type KeyStatus = { ok: boolean; path: string; sealed: boolean; kid?: string; store_kid: string | null; problem?: string };
export type CredentialWrite = { action: string; name: string; committed: boolean; problems: string[] };
export type NodeToken = {
  id: string;
  node: string;
  prefix: string;
  created_by: string | null;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};
export type CredentialEvent = {
  at: string;
  action: string;
  credential: string | null;
  node: string | null;
  actor: string | null;
  detail: string | null;
};

export const credentialsApi = {
  list: (source?: string) =>
    call<{ credentials: StoredCredential[]; key: KeyStatus }>(
      "/api/credentials" + (source ? `?source=${encodeURIComponent(source)}` : ""),
    ),
  create: (body: { name: string; secret: string; kind: string; username?: string; description?: string; source_kind?: string }) =>
    post<CredentialWrite>("/api/credentials", body),
  update: (name: string, body: { secret?: string; username?: string; description?: string }) =>
    call<CredentialWrite>(`/api/credentials/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify(body) }),
  remove: (name: string) =>
    call<CredentialWrite>(`/api/credentials/${encodeURIComponent(name)}`, { method: "DELETE" }),
  events: (source?: string, limit = 50) =>
    call<{ events: CredentialEvent[] }>(
      `/api/credentials/events?limit=${limit}` + (source ? `&source=${encodeURIComponent(source)}` : ""),
    ),
  tokens: (node: string) => call<{ tokens: NodeToken[] }>(`/api/nodes/${encodeURIComponent(node)}/tokens`),
  revokeTokens: (node: string) =>
    call<CredentialWrite>(`/api/nodes/${encodeURIComponent(node)}/tokens`, { method: "DELETE" }),
};

// Publish (0.14.0): what of the model is in the data foundation.
export type PublishArea = "buildings" | "spatial" | "mechanical" | "utilities" | "wiki" | "points";
export type AreaState = {
  status: "never" | "changed" | "current";
  publish_no: number | null;
  published_at: string | null;
  published_by: string | null;
  items: number | null; // what the last publish wrote
  blocked: string | null; // why it cannot be published yet
  count: number; // what the model holds now: floors and rooms, or equipment, zones and loops
};
// A building's point data (0.19.0). `status` is its points as published:
// never (not started), current, or changed (a point bound, changed or removed
// since, which waits for a person). `streaming` is whether its samples are
// being copied to the store now.
export type PointsState = AreaState & {
  streaming: boolean;
  started_at: string | null;
  started_by: string | null;
  stopped_at: string | null;
  stopped_by: string | null;
  newest_sent: string | null; // the newest sample in the store
  last_run_at: string | null;
  last_error: string | null; // why the last run sent nothing
  flowing: number; // points whose samples are being sent
  waiting: number; // bound points held for a person
  removed: number; // published points gone from the model; their samples stay
};
// A sampling rule (0.19.1): which samples of a group of points are kept in the
// data foundation. Set by asking the agent; read here.
export type SamplingRule = {
  id: string;
  target: "all" | "kind" | "class";
  group: string; // how it is asked for: all | kind:bool | brick:Energy_Sensor
  group_words: string;
  default: boolean; // by kind of value, or for any other point: not a rule for a class
  keep: "every" | "interval" | "change";
  words: string; // "every 15 minutes, on the clock"
  set_by: string | null;
  set_at: string | null;
  points: number; // bound points it decides for now
  problem: string | null; // why it decides nothing
};
// read_every: how often the devices are read, which is what "every sample" comes to
export type SamplingRules = { rules: SamplingRule[]; points: number; read_every: string | null };
export type PublishStore = {
  host: string | null;
  port: number;
  database: string;
  username: string | null;
  secure: boolean;
  password_set: boolean;
  sample_days: number; // how long Plenum keeps a sample once it is in the store
  configured: boolean;
  problems: string[];
};
export type PublishBuilding = {
  id: string;
  name: string;
  code: string | null;
  site: string | null;
  hidden: boolean;
  spatial: AreaState;
  mechanical: AreaState;
  utilities: AreaState;
  wiki: AreaState; // its wiki page (0.15.0): count is 1 when it has one
  points: PointsState; // its point data (0.19.0): count is its bound points
};
export type PublishStatus = {
  store: PublishStore;
  design_version: number;
  building_list: AreaState;
  building_count: number;
  buildings: PublishBuilding[];
  unplaced: Record<string, string[]>; // equipment, zones, loops, meters in no building
  added: string[];
  records_changed: number; // buildings whose own record the store does not hold as the model has it // building totals that are several meters added together, in words
  log: {
    publish_no: number;
    published_at: string;
    published_by: string | null;
    building: string | null;
    area: string;
    rows: number;
  }[];
};
export type PublishResult = {
  action?: string;
  area: string;
  target: { id: string; name: string } | null;
  committed: boolean;
  publish_no: number | null;
  changed: boolean;
  items: number;
  rows: Record<string, number>;
  dropped: string[];
  record: boolean; // a spatial or wiki publish that also sends the building's own record
  withdrawn?: boolean; // a wiki publish of a page that was taken down: it leaves the store
  problems: string[];
};
// Every area published before and changed since, published again in one step (0.14.5).
export type PublishChangedResult = {
  committed: boolean;
  areas: { building: string; code: string | null; area: string; first: boolean }[];
  problems: string[];
};
export type StartAllResult = {
  committed: boolean;
  buildings: { building: string; code: string | null; points: number; again: boolean }[];
  skipped: { building: string; code: string | null; why: string }[];
  started: string[];
  problems: string[];
};
export type PublishStoreIn = {
  host: string;
  username: string;
  port: number;
  database: string;
  secure: boolean;
  password?: string;
  sample_days?: number;
};

// A building's wiki page (0.15.0): conventions, history and quirks, in Markdown.
export type WikiLine = {
  id: string;
  name: string;
  code: string | null;
  site: string | null;
  hidden: boolean;
  has_page: boolean;
  chars: number;
  revision: number | null;
  updated_at: string | null;
  updated_by: string | null;
};
export type WikiRevision = {
  revision: number;
  saved_at: string | null;
  saved_by: string | null;
  note: string | null;
  chars: number; // 0: the page was taken down by that save
};
export type WikiPage = {
  building: { id: string; name: string; curie: string } | null;
  code: string | null;
  text: string | null; // Markdown; null: no page (or no such revision)
  revision: number | null;
  current_revision: number | null;
  updated_at: string | null;
  updated_by: string | null;
  history: WikiRevision[];
  buildings: WikiLine[];
  max_chars: number;
  problems: string[];
};
export type WikiEditResult = {
  committed: boolean;
  changed: boolean;
  before: { revision: number | null; chars: number };
  after: { revision: number | null; chars: number };
  problems: string[];
  notes: string[];
};
export const wikiApi = {
  list: (hidden = false) => call<WikiPage>(`/api/wiki${hidden ? "?hidden=true" : ""}`),
  get: (building: string, revision?: number) =>
    call<WikiPage>(`/api/wiki/${encodeURIComponent(building)}${revision ? `?revision=${revision}` : ""}`),
  save: (building: string, text: string, note: string | null) =>
    call<WikiEditResult>(`/api/wiki/${encodeURIComponent(building)}`, {
      method: "PUT",
      body: JSON.stringify({ text, note, commit: true }),
    }),
};

// Data quality (0.20.0): what the checks found in a building's samples, and
// device health. Times are UTC with no zone (`utc()` below reads them).
export type QualityKind = "missing" | "flatline" | "range" | "spike" | "counter" | "custom";
export type Health = {
  delivery: number | null; // percent of the samples due that arrived
  data: number | null; // percent of the samples that arrived with no finding
  colour: "green" | "yellow" | "red" | "none";
  expected: number;
  received: number;
  flagged: number;
  days: number;
};
export type QualityFinding = {
  id: string;
  kind: QualityKind;
  point_id: string;
  point: string;
  owner: string;
  unit: string | null;
  started_at: string;
  ended_at: string | null; // null: still going on
  samples: number;
  words: string;
  area: QualityArea;
  outcome: QualityOutcome | "fill" | null; // null: nobody has said what happens to it
  outcome_words: string;
  decided_by: string | null;
  decided_at: string | null;
  note: string | null;
  correction: string | null; // a fill or an exclusion in the store, to undo it by
  batch?: string | null; // it was filled together with others
  method: string | null; // how it was filled, in words
  critical: boolean; // a critical point's: never cleaned by Plenum itself, listed first (0.33.0)
  by_rule: boolean; // Plenum cleaned it itself, by the owner's rule
};
// what a person said happens to a finding (0.20.3)
export type QualityOutcome = "source" | "exclude" | "dismiss";
export type QualityArea = "utility" | "mechanical"; // utility: the point is a meter's
// devices of one node that went quiet together: one finding, not one a point
export type QualityOutage = {
  node: string;
  started_at: string;
  ended_at: string | null;
  devices: number;
  points: number;
  words: string;
  labels: string[];
  ids: string[]; // the findings it stands for: decided together
  outcome: QualityOutcome | "fill" | "mixed" | null;
  critical: number; // of its points, critical ones: never filled with the rest
  batch: string | null; // they were all filled together: one undo, by this
};
export type QualityGroup = {
  kind: QualityKind;
  kind_words: string;
  started_at: string;
  ended_at: string | null;
  points: number;
  words: string;
  findings: QualityFinding[];
  area: QualityArea;
  outcome: QualityOutcome | "fill" | "mixed" | null; // the findings' when they agree
  critical: boolean; // one of its points is critical
  by_rule: boolean; // Plenum cleaned every one of them itself
  batch: string | null; // they were all filled together: one undo, by this
};
export type QualityDevice = {
  id: string | null;
  label: string;
  health: Health;
  points: number;
  now: number;
  groups: QualityGroup[];
};
export type QualityFindings = {
  target: { id: string; name: string } | null;
  streaming: boolean;
  look_back_from: string | null;
  checked_through: string | null;
  last_error: string | null;
  since: string | null;
  total: number;
  now: number;
  utility: number;
  mechanical: number;
  undecided: number; // of them, nobody has said what happens to it
  critical: number; // of them, on a critical point
  by_rule: number; // of them, cleaned by Plenum itself
  truncated: boolean; // more matched than are listed; those going on now come first
  listed: number;
  outages: QualityOutage[];
  devices: QualityDevice[];
  problems: string[];
};
export type DeviceHealth = {
  id: string | null;
  label: string;
  building_id: string | null;
  points: number;
  now: number;
  health: Health;
};
// Trends (0.22.0). A value is [time (UTC), value, lowest, highest, mark]:
// lowest and highest only with an interval; mark says a person filled it
// ("estimated") or took its value out ("excluded").
export type TrendValue = [string, number | null, number | null, number | null, "estimated" | "excluded" | null];
export type TrendFinding = {
  id: string;
  kind: string;
  started_at: string;
  ended_at: string | null;
  words: string;
  outcome: string | null;
  outcome_words: string;
};
export type TrendPoint = {
  id: string;
  name: string;
  owner: string;
  owner_kind: string;
  building: string;
  class_label: string;
  unit: string | null;
  kind: string; // "number" or "bool"
  virtual: boolean;
  samples: number;
  values: TrendValue[];
  findings: TrendFinding[];
  problem: string | null; // why it has nothing to show
};
export type TrendResult = {
  start: string;
  end: string;
  interval_s: number; // 0: every sample
  interval: string;
  time_zone: string;
  points: TrendPoint[];
  problems: string[];
};
export type QualitySeries = {
  point: { id: string; name: string } | null;
  kind: string;
  unit: string | null;
  start: string;
  end: string;
  bucket_s: number; // 0: every sample; else each value is an interval's mean, with its low and high
  samples: number;
  rolls_over_at: number | null; // a counter seen to roll over here: not a fault
  values: [string, number | null, number | null, number | null][];
  // ranges a person corrected in the store: first, last, "estimated" or "excluded"
  corrected: [string, string, "estimated" | "excluded"][];
  findings: QualityFinding[];
  problems: string[];
};
// Fills (0.20.5): what each way to fill would put in a finding's range,
// seen on the graph before one is chosen.
export type QualityFillMethod = {
  method: "manual" | "hold" | "line" | "spread" | "typical" | "similar" | "file";
  words: string;
  usable: boolean;
  why_not: string | null;
  suggested: boolean;
  hint: boolean; // not Plenum's suggestion, but the way to look at first here (0.35.0)
  first: number | null;
  last: number | null;
  values: [string, number][]; // thinned for the graph
};
export type QualityPreview = {
  finding: string | null;
  unit: string | null;
  samples: number;
  added: boolean; // samples are added to a gap, not put over measured ones
  methods: QualityFillMethod[];
  suggested: string | null;
  hint: string | null;
  other: string | null; // From a similar point: the point it was worked out from
  others: QualityOther[]; // the points of the same equipment looked at, the closest first
  note: string;
  problems: string[];
};
// 0.35.0: a point that could fill this one, with how closely the two moved
// together over the week before (0 to 1).
export type QualityOther = { point_id: string; point: string; unit: string | null; match: number; samples: number; usable: boolean };
// What the ways added in 0.35.0 need: the other point, or a file's values.
export type QualityMore = { value?: number; other?: string; similar?: boolean; series?: [string, number][]; source?: string };
export type QualityFixed = { correction: string | null; samples: number; note: string; committed: boolean; problems: string[] };
// 0.34.1: many findings filled at once, each by Plenum's suggestion (an
// outage, a line of several points). The dry run is the count shown first.
export type QualityFilledMany = {
  asked: number;
  findings: number; // filled, or that would be
  points: number;
  samples: number;
  by_method: Record<string, number>; // the way, in words -> findings
  left: Record<string, number>; // why not, in words -> findings
  left_points: number;
  critical: number; // of `findings`, on a critical point (only when they were asked for)
  batch: string | null; // what was filled together: one undo, by this
  note: string;
  committed: boolean;
  problems: string[];
};
// fills made together: one line of the history, one undo
export type QualityBatch = {
  id: string;
  findings: number;
  points: number;
  samples: number;
  methods: Record<string, number>;
  first_ts: string;
  last_ts: string;
  live: number; // of them, still in the store
  unfinished: number;
  made_by: string | null;
  made_at: string | null;
  undone_by: string | null;
  undone_at: string | null;
  words: string;
};
export type QualityCorrection = {
  id: string;
  finding_id: string;
  point: string;
  outcome: "fill" | "exclude";
  words: string;
  samples: number;
  added: boolean;
  first_ts: string;
  last_ts: string;
  state: "writing" | "done" | "undone" | "failed";
  made_by: string | null;
  made_at: string | null;
  undone_by: string | null;
  undone_at: string | null;
  error: string | null;
  // Plenum made it itself: the rule that allowed it (0.33.0)
  auto: { kind: QualityKind; days: number; limit_minutes: number; method: string } | null;
  source: string | null; // where its values came from: the other point, or the file (0.35.0)
};
// 0.33.0: which points are critical, and what Plenum cleans without asking
export type QualityCritical = {
  id: string;
  group: string | null; // a point class; null: every point
  group_words: string;
  on: string | null; // the class of what the point is on; null: anywhere
  on_words: string;
  point_id: string | null;
  critical: boolean;
  origin: "plenum" | "owner";
  words: string;
  points: number;
  set_by: string | null;
  set_at: string | null;
  problem: string | null;
};
export type QualityCriticals = {
  lines: QualityCritical[];
  points: number;
  groups: { group: string; words: string; points: number }[];
  on: { on: string; words: string; points: number }[];
};
export type QualityCriticalIn = { group?: string; on?: string; point?: string; critical?: boolean; remove?: boolean; commit?: boolean };
export type QualityCriticalSet = { line: QualityCritical | null; removed: boolean; note: string; committed: boolean; problems: string[] };
export type QualityAutoKind = "missing" | "spike" | "range" | "counter";
export type QualityAutoSettings = {
  on: boolean;
  missing: boolean;
  spike: boolean;
  range: boolean;
  counter: boolean;
  established_days: number;
  long_days: number;
  short_minutes: number;
  long_minutes: number;
  per_day: number;
  set_by: string | null;
  set_at: string | null;
};
export type QualityAuto = {
  auto: QualityAutoSettings;
  kinds: QualityAutoKind[];
  cleaning: boolean;
  // what the next run would clean; null: the store could not be read
  // `words` says it all in outages and events first, points second (0.34.1)
  would: {
    findings: number;
    points: number;
    by_kind: Record<string, number>;
    left: Record<string, number>;
    more: boolean;
    outages: number;
    events: number;
    left_outages: number;
    left_events: number;
    left_points: number;
    left_in: Record<string, { findings: number; outages: number; events: number; points: number }>;
    words: string;
  } | null;
  cleaned_7d: number;
  note: string;
  committed: boolean;
  problems: string[];
};
export type QualityAutoIn = Partial<Omit<QualityAutoSettings, "set_by" | "set_at">> & { commit?: boolean };
export type QualityRange = {
  points: number;
  found: number;
  committed: boolean;
  more: boolean;
  checked_through: string | null;
  problems: string[];
};
export type QualityDecided = {
  outcome: QualityOutcome | null;
  outcome_words: string;
  decided: number;
  rules: string[]; // checks turned off for a point, in words
  note: string;
  committed: boolean;
  problems: string[];
};
// A rule (0.20.3): what a check takes for a finding, for a group of points.
// Read and set on the Data quality page's Rules tab (0.32.2), or by asking.
export type QualityRule = {
  id: string;
  check: QualityKind;
  target: "kind" | "class" | "point";
  group: string;
  group_words: string;
  unit: string | null;
  off: boolean;
  low: number | null;
  high: number | null;
  size: number | null;
  hours: number | null;
  zero_ok: boolean | null;
  intervals: number | null;
  words: string;
  set_by: string | null;
  set_at: string | null;
  points: number; // points in the store its group has
  problem: string | null;
};
// what a rule can be for, of the points in the store: a kind of value or a
// Brick class, with how many points it has and the units they are in
export type QualityRuleGroup = { group: string; words: string; target: "kind" | "class"; points: number; units: string[] };
export type QualityRuleIn = {
  check: string;
  group: string;
  unit?: string;
  remove?: boolean;
  off?: boolean;
  low?: number;
  high?: number;
  size?: number;
  hours?: number;
  zero_ok?: boolean;
  intervals?: number;
  commit: boolean;
};
// a rule set or taken away, or on a dry run what would be
export type QualityRuleSet = { rule: QualityRule | null; before: string | null; note: string; committed: boolean; problems: string[] };
// A saved custom check (0.20.6): a condition, true of a bad sample, for a
// group of points. Set by asking the agent; read and removed on the Data
// quality page's Rules tab.
export type QualityCheck = {
  id: string;
  name: string;
  group_words: string;
  words: string; // the condition, and how long it must hold
  off: boolean;
  set_by: string | null;
  points: number; // points in the store its group has
  checked: number; // of them, how many it can check
  problem: string | null;
  group: string; // as it is asked for
  condition: string;
  minutes: number;
  unit: string | null;
  time_zone: string | null; // where its hour and weekday are read
  method: QualityLearn | null; // a check that learns what is usual: it has no condition
  level: QualityLevel | null;
  least: number | null; // a check that learns: nearer to usual than this is nothing
};
export type QualityLearn = "unusual" | "pattern" | "shift";
export type QualityLevel = "low" | "normal" | "high";
export type QualityCheckIn = { name: string; group: string; condition?: string; minutes?: number; unit?: string | null; time_zone?: string | null; method?: QualityLearn; level?: QualityLevel; least?: number; off?: boolean; commit?: boolean };
export type QualityCheckSet = { check: QualityCheck | null; before: string | null; note: string; committed: boolean; problems: string[] };
export type QualityLook = {
  condition: string;
  group_words: string;
  points: number;
  checked: number;
  total: number;
  found: { point_id: string; point: string; owner: string; unit: string | null; started_at: string; ended_at: string; samples: number; low: number | null; high: number | null; usual_low: number | null; usual_high: number | null }[];
  truncated: boolean;
  note: string;
  problems: string[];
};
export type QualityCheckNames = { group_words: string; points: number; names: { name: string; kind: "class" | "point"; points: number }[]; problems: string[] };
export type QualityRules = {
  rules: QualityRule[];
  defaults: { group: string; group_words: string; unit: string | null; check: QualityKind; words: string }[];
};
// a time the API gives without a zone is UTC
export const utc = (t: string) => new Date(/[zZ]|[+-]\d\d:\d\d$/.test(t) ? t : t + "Z");

// 0.38.1: every building with how much is waiting for a person in it
export type QualityBuilding = {
  id: string;
  name: string;
  site: string | null;
  streaming: boolean;
  checked_through: string | null;
  last_error: string | null;
  waiting: number; // what the building's own list opens on, counted the same way
  now: number; // of them, still going on
  critical: number; // of them, on a critical point
  outages: number;
};
export type QualityBuildings = { since: string; waiting: number; critical: number; with_some: number; buildings: QualityBuilding[] };

export const qualityApi = {
  buildings: () => call<QualityBuildings>("/api/quality/buildings"),
  findings: (building: string, opts: { kind?: string; state?: string; since?: string; area?: string; outcome?: string } = {}) =>
    call<QualityFindings>(`/api/quality${q({ building, ...opts })}`),
  health: (building?: string) =>
    call<{ days: number; green: number; yellow: number; devices: DeviceHealth[] }>(`/api/quality/health${q({ building })}`),
  series: (point: string, start: string, end: string) =>
    call<QualitySeries>(`/api/quality/series${q({ point, start, end })}`),
  check: (building: string, start: string, end: string, commit: boolean) =>
    call<QualityRange>("/api/quality/check", { method: "POST", body: JSON.stringify({ building, start, end, commit }) }),
  // outcome "open" takes a decision back; again: with dismiss, the check goes off for the point
  decide: (ids: string[], outcome: QualityOutcome | "open", note?: string, again = false) =>
    call<QualityDecided>("/api/quality/decide", { method: "POST", body: JSON.stringify({ ids, outcome, note, again, commit: true }) }),
  rules: () => call<QualityRules>("/api/quality/rules"),
  ruleGroups: () => call<{ groups: QualityRuleGroup[] }>("/api/quality/rules/groups"),
  setRule: (body: QualityRuleIn) => call<QualityRuleSet>("/api/quality/rules", { method: "POST", body: JSON.stringify(body) }),
  checks: () => call<{ checks: QualityCheck[] }>("/api/quality/checks"),
  critical: () => call<QualityCriticals>("/api/quality/critical"),
  setCritical: (body: QualityCriticalIn) => call<QualityCriticalSet>("/api/quality/critical", { method: "POST", body: JSON.stringify(body) }),
  auto: (count = true) => call<QualityAuto>(`/api/quality/auto${q({ count })}`),
  setAuto: (body: QualityAutoIn) => call<QualityAuto>("/api/quality/auto", { method: "POST", body: JSON.stringify(body) }),
  removeCheck: (name: string) =>
    call<{ committed: boolean; problems: string[] }>("/api/quality/checks/remove", { method: "POST", body: JSON.stringify({ name, commit: true }) }),
  // a file's values are too long for an address: with them it is asked by POST
  preview: (finding: string, o: QualityMore = {}) =>
    o.series
      ? call<QualityPreview>("/api/quality/preview", { method: "POST", body: JSON.stringify({ finding, value: o.value, other: o.other, similar: !!o.similar, series: o.series }) })
      : call<QualityPreview>(`/api/quality/preview${q({ finding, value: o.value, other: o.other, similar: o.similar ? true : undefined })}`),
  fill: (finding: string, method: string, o: QualityMore = {}, note?: string) =>
    call<QualityFixed>("/api/quality/fill", {
      method: "POST",
      body: JSON.stringify({ finding, method, value: o.value, other: method === "similar" ? o.other : undefined, series: method === "file" ? o.series : undefined, source: method === "file" ? o.source : undefined, note, commit: true }),
    }),
  // 0.35.0: a custom check written on the Rules tab. `commit` false checks it
  // as it is typed and says how many points it would check; a look tries it
  // over the building's last days and saves nothing.
  setCheck: (body: QualityCheckIn) => call<QualityCheckSet>("/api/quality/checks", { method: "POST", body: JSON.stringify(body) }),
  lookCheck: (body: { building: string; group: string; condition?: string; minutes?: number; unit?: string | null; time_zone?: string | null; method?: QualityLearn; level?: QualityLevel; least?: number; days?: number }) =>
    call<QualityLook>("/api/quality/checks/look", { method: "POST", body: JSON.stringify(body) }),
  checkNames: (group: string, unit?: string | null) => call<QualityCheckNames>(`/api/quality/checks/names${q({ group, unit: unit ?? undefined })}`),
  undo: (correction: string) =>
    call<{ samples: number; note: string; committed: boolean; problems: string[] }>("/api/quality/undo", {
      method: "POST",
      body: JSON.stringify({ correction, commit: true }),
    }),
  // every one of these findings by Plenum's suggestion; `commit` false: only count
  fillSuggested: (ids: string[], commit: boolean, include_critical = false) =>
    call<QualityFilledMany>("/api/quality/fill-suggested", { method: "POST", body: JSON.stringify({ ids, commit, include_critical }) }),
  undoBatch: (batch: string) =>
    call<{ corrections: number; samples: number; note: string; committed: boolean; problems: string[] }>("/api/quality/undo", {
      method: "POST",
      body: JSON.stringify({ batch, commit: true }),
    }),
  corrections: (building: string) =>
    call<{ corrections: QualityCorrection[]; batches: QualityBatch[]; problems: string[] }>(`/api/quality/corrections${q({ building })}`),
};

// History import (0.29.0; docs/publish.md): a building's past samples wait
// in a landing table in the store and are copied into point data by month.
export type HistoryMonth = {
  month: string; // 2025-03
  landed: number;
  state: "waiting" | "copied" | "failed" | "copying";
  copied: number | null;
  would_add?: number | null; // a dry run of a copy: samples it would add now
  copied_at: string | null;
  copied_by: string | null;
  cleared_at: string | null;
  error: string | null;
};
export type HistoryLeftOut = { point: string; why: string };
export type HistoryStatus = {
  target: { id: string; name: string } | null;
  points: number;
  with_id: number;
  landed: number;
  sources: number;
  months: HistoryMonth[];
  no_history: string[];
  no_history_count: number;
  left_out: HistoryLeftOut[];
  waiting: number;
  can_clear: boolean;
  why_not: string | null;
  unclaimed: { source_id: string; samples: number; first: string; last: string }[];
  unclaimed_count: number;
  unclaimed_samples: number;
  problems: string[];
};
export type HistoryLoad = {
  file: string;
  samples: number;
  sources: number;
  first: string | null;
  last: string | null;
  skipped: number;
  committed: boolean;
  problems: string[];
};
export type HistoryCopy = {
  months: HistoryMonth[];
  landed: number;
  samples: number;
  points: number;
  left_out: HistoryLeftOut[];
  note: string;
  committed: boolean;
  problems: string[];
};
export type HistoryClear = { samples: number; note: string; committed: boolean; problems: string[] };

export const historyApi = {
  status: (building: string) => call<HistoryStatus>(`/api/history?building=${encodeURIComponent(building)}`),
  load: (file: string, commit: boolean) =>
    call<HistoryLoad>("/api/history/load", { method: "POST", body: JSON.stringify({ file, commit }) }),
  // one month at a time from the screen, so that it can say how far it is
  copy: (building: string, commit: boolean, month?: string, again = false) =>
    call<HistoryCopy>(`/api/history/${encodeURIComponent(building)}/copy`, {
      method: "POST",
      body: JSON.stringify({ commit, month: month ?? null, again }),
    }),
  clear: (building: string, commit: boolean) =>
    call<HistoryClear>(`/api/history/${encodeURIComponent(building)}/clear`, {
      method: "POST",
      body: JSON.stringify({ commit }),
    }),
};

export const publishApi = {
  status: () => call<PublishStatus>("/api/publish"),
  publish: (area: PublishArea, building: string | null, commit: boolean) =>
    call<PublishResult>("/api/publish", { method: "POST", body: JSON.stringify({ area, building, commit }) }),
  // everything that needs a publish: changed since, and (first) built and never published
  changed: (commit: boolean, first = true) =>
    call<PublishChangedResult>("/api/publish/changed", { method: "POST", body: JSON.stringify({ commit, first }) }),
  // Point data: start (publishes the building's points, then its samples flow) or stop
  stream: (building: string, on: boolean, commit: boolean) =>
    call<PublishResult>("/api/publish/stream", { method: "POST", body: JSON.stringify({ building, on, commit }) }),
  // Start streaming all (0.42.1): every building that can start and is not streaming
  streamAll: (commit: boolean) =>
    call<StartAllResult>("/api/publish/stream-all", { method: "POST", body: JSON.stringify({ commit }) }),
  sampling: () => call<SamplingRules>("/api/sampling"),
  store: () => call<PublishStore>("/api/settings/publish"),
  saveStore: (body: PublishStoreIn) =>
    call<PublishStore>("/api/settings/publish", { method: "PUT", body: JSON.stringify(body) }),
  testStore: () =>
    call<{ ok: boolean; version: string | null; database: string | null; problems: string[] }>(
      "/api/settings/publish/test",
      { method: "POST" },
    ),
};

export const settingsApi = {
  owner: () => call<Owner>("/api/settings/owner"),
  saveOwner: (owner_name: string | null) =>
    call<Owner>("/api/settings/owner", { method: "PUT", body: JSON.stringify({ owner_name }) }),
  mcp: () => call<{ allow_builds: boolean }>("/api/settings/mcp"),
  saveMcp: (allow_builds: boolean) =>
    call<{ allow_builds: boolean }>("/api/settings/mcp", { method: "PUT", body: JSON.stringify({ allow_builds }) }),
  agent: () =>
    call<{ fields: SettingField[]; config: AgentConfig; providers: ModelProvider[] }>("/api/settings/agent"),
  save: (changes: Record<string, string | null>) =>
    call<{ fields: SettingField[]; config: AgentConfig; providers: ModelProvider[] }>("/api/settings/agent", {
      method: "PUT",
      body: JSON.stringify(changes),
    }),
  test: () =>
    call<{ ok: boolean; model?: string; reply?: string; error?: string }>("/api/settings/agent/test", {
      method: "POST",
    }),
};

export type Recommendation = { column: string; role: string; reason: string };
export const recommendRoles = (file: string, columns: ColumnInfo[]) =>
  post<{ recommendations: Recommendation[]; model?: string; error?: string }>("/api/agent/recommend-roles", {
    file,
    columns,
  });

// What the operator is looking at, for the agent panel. Pages publish it;
// the panel sends it with each message so "this file" means the one on screen.
export const screenContext: Record<string, string | undefined> = {};
export function setScreenContext(ctx: Record<string, string | undefined>) {
  for (const k of Object.keys(screenContext)) delete screenContext[k];
  Object.assign(screenContext, ctx);
}

// Alerts (0.25.0, docs/alerts.md): where a Diagnostics warning is sent.
export type AlertField = { key: string; secret: boolean; source: "server" | "app" | null; value: string | null; length: number };
export type AlertRow = { warning_id: string; text: string; first_seen: string; closed_at: string | null; state: "held" | "standing" | "ended"; told: string; error: string | null };
export type Alerts = {
  webhook: string | null; // the webhook's host, never its address
  email_to: string[];
  way: string; // how alerts are sent: a row of WAYS in Alerts.tsx, or ""
  email_by: string | null; // in words; null: email is not set up
  mail_server: string | null;
  hold_minutes: number;
  problems: string[];
  recent: AlertRow[];
  fields: AlertField[];
};
export const alertsApi = {
  read: () => call<Alerts>("/api/diagnostics/alerts"),
  save: (changes: Record<string, string | null>) => call<Alerts>("/api/diagnostics/alerts", { method: "PUT", body: JSON.stringify(changes) }),
  test: () => call<{ ok: boolean; sent_to: string[]; problems: string[] }>("/api/diagnostics/alerts/test", { method: "POST" }),
};

// Activity (0.26.0, docs/activity.md): who changed what, and when.
export type ActivityLine = { area: string; text: string };
export type ActivityEntry = { at: string; who: string; via: string; lines: ActivityLine[] };
export type ActivityDoc = { entries: ActivityEntry[]; older: string | null; people: string[]; areas: string[]; kept_since: string | null };
export const activityApi = {
  read: (p: { before?: string; who?: string; area?: string; q?: string }) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(p)) if (v) qs.set(k, v);
    const tail = qs.toString();
    return call<ActivityDoc>(`/api/activity${tail ? `?${tail}` : ""}`);
  },
};

// Sync sources (0.30.0; docs/data-integration.md): systems that hold samples
// with their own times and send them to Plenum. Their points show on Data
// sources as groups, under the Sync sources kind.
export type SyncSource = {
  code: string;
  label: string;
  groups: number;
  points: number;
  bound_points: number;
  seen_at: string | null;
  sender: string | null;
  points_at: string | null;
  samples_at: string | null;
  samples: number;
  refused: number;
  last_refusal: string | null;
  token: string | null; // the active token's first characters, never the token
  status: "never" | "ok" | "quiet";
  interval_s: number | null;
  scope: string | null; // the one project at the source it is for; null: any
  points_asked_at: string | null; // a learn was asked and no whole list has ended since
  listed: number | null; // how many points its last whole list had
  // who sends: a sender outside Plenum, Plenum's own MQTT listener, or Plenum's own Haystack reader
  via: "sender" | "mqtt" | "haystack";
};
export type SyncSourceWrite = {
  code: string;
  label: string;
  scope: string | null;
  token: string; // once, when committed
  prefix: string;
  revoked: number;
  committed: boolean;
  problems: string[];
};
// One level of a source's points (0.30.1): its sites, a site's equipment, or
// an equipment's points. "" is the points on no equipment.
// path (0.34.2): the group's levels at the source, outermost first; [name] where it gave none
export type SyncSite = { id: string; name: string; enabled: boolean; points: number; bound: number; equips: number; path?: string[] };
// path: where it is inside its site as the source arranges it (0.40.1)
export type SyncEquip = { name: string; points: number; bound: number; path?: string[] };
export type SyncTree = {
  source: string;
  label: string;
  level: "sites" | "equips" | "points";
  sites: SyncSite[];
  equips: SyncEquip[];
  points: LearnedPoint[];
  truncated: boolean;
};
// A source's point that is in the model, and where it is.
export type SyncBoundPoint = {
  id: string;
  name: string;
  on: string | null;
  source_name: string;
  site: string;
  equip: string | null;
  kind: string | null;
  unit: string | null;
  received_through: string | null;
  samples: number;
  missing: boolean;
};
// Bring in past data (0.41.0; docs/data-integration.md): a person asks a
// sync source for the history it holds from before Plenum. Its sender picks
// the request up and sends a month at a time; Plenum copies each month.
export type PastSite = {
  id: string;
  name: string;
  points: number;
  bound: number;
  ready: number; // points that take past data from it
  sent_from: string | null; // 2024-01: how far back they have all been sent
  asked: boolean;
};
export type PastMonth = {
  month: string;
  state: "waiting" | "sending" | "sent" | "copied" | "skipped" | "failed";
  points: number | null;
  sent_rows: number | null;
  samples: number | null;
  note: string | null;
  error: string | null;
  sent_at: string | null;
  copied_at: string | null;
};
export type PastRequest = {
  id: string;
  source: string;
  site: string;
  site_id: string;
  since: string;
  until: string;
  again: boolean;
  state: "waiting" | "sending" | "done" | "stopped" | "cancelled";
  error: string | null;
  asked_by: string | null;
  asked_at: string;
  ended_at: string | null;
  months_all: number;
  months_done: number;
  sent_rows: number;
  samples: number;
  months: PastMonth[];
};
export type PastStatus = {
  source: string | null;
  label: string | null;
  sender: string | null;
  seen_at: string | null;
  sites: PastSite[];
  requests: PastRequest[];
  problems: string[];
};
export type PastAsk = {
  source: string;
  since: string;
  until: string;
  sites: { site: string; site_id: string; points: number; months: number; request?: string }[];
  points: number;
  note: string;
  committed: boolean;
  problems: string[];
};
export type PastChange = { request: string; site: string; state: string; note: string; committed: boolean; problems: string[] };

export const syncApi = {
  past: (code: string) => call<PastStatus>(`/api/sync-sources/${encodeURIComponent(code)}/past`),
  askPast: (code: string, body: { site: string | null; since: string | null; again: boolean; commit: boolean }) =>
    call<PastAsk>(`/api/sync-sources/${encodeURIComponent(code)}/past`, { method: "POST", body: JSON.stringify(body) }),
  cancelPast: (code: string, id: string, commit: boolean) =>
    call<PastChange>(`/api/sync-sources/${encodeURIComponent(code)}/past/${encodeURIComponent(id)}/cancel`, { method: "POST", body: JSON.stringify({ commit }) }),
  retryPast: (code: string, id: string, commit: boolean) =>
    call<PastChange>(`/api/sync-sources/${encodeURIComponent(code)}/past/${encodeURIComponent(id)}/retry`, { method: "POST", body: JSON.stringify({ commit }) }),
  tree: (code: string, p: { site?: string; equip?: string; place?: string[]; find?: string; unbound?: boolean } = {}) => {
    const qs = new URLSearchParams();
    if (p.site) qs.set("site", p.site);
    if (p.equip !== undefined) qs.set("equip", p.equip);
    if (p.place !== undefined) qs.set("place", JSON.stringify(p.place));
    if (p.find) qs.set("find", p.find);
    if (p.unbound) qs.set("unbound", "true");
    const tail = qs.toString();
    return call<SyncTree>(`/api/sync-sources/${encodeURIComponent(code)}/tree${tail ? `?${tail}` : ""}`);
  },
  points: (code: string) => call<{ source: string; label: string; points: SyncBoundPoint[] }>(`/api/sync-sources/${encodeURIComponent(code)}/points`),
  sources: () => call<{ sources: SyncSource[] }>("/api/sync-sources"),
  add: (code: string, label: string, commit: boolean) =>
    call<SyncSourceWrite>("/api/sync-sources", { method: "POST", body: JSON.stringify({ code, label: label || null, commit }) }),
  set: (code: string, scope: string, commit: boolean) =>
    call<SyncSourceWrite>(`/api/sync-sources/${encodeURIComponent(code)}`, { method: "POST", body: JSON.stringify({ scope: scope || null, commit }) }),
  learn: (code: string, commit: boolean) =>
    call<SyncSourceWrite>(`/api/sync-sources/${encodeURIComponent(code)}/learn`, { method: "POST", body: JSON.stringify({ commit }) }),
  renew: (code: string, commit: boolean) =>
    call<SyncSourceWrite>(`/api/sync-sources/${encodeURIComponent(code)}/token`, { method: "POST", body: JSON.stringify({ commit }) }),
};

// MQTT sources (0.31.0; docs/data-integration.md): brokers Plenum listens to.
// A source's devices and values are a sync source's tree (syncApi.tree with
// its code); what is here is the broker, the layout and what the listener saw.
export type MqttLayout = {
  kind: "json" | "value";
  device_part?: number | null; // which part of the topic is the device, from 1
  values_at?: string; // where the values are in the message; "" the top level
  time_at?: string | null;
  name_at?: string | null;
  group_at?: string | null;
};
export type MqttPreset = { label: string; about: string; topics: string[]; layout: MqttLayout };
export type MqttSource = {
  code: string;
  label: string;
  host: string;
  port: number;
  tls: boolean;
  ca_file: string | null;
  credential: string | null; // the login's name in the credential store, never the login
  client_id: string;
  topics: string[];
  layout: MqttLayout;
  discover: boolean;
  enabled: boolean;
  groups: number;
  points: number;
  bound_points: number;
  samples: number;
  refused: number;
  last_refusal: string | null;
  status: "off" | "no listener" | "connected" | "not connected";
  since: string | null;
  last_error: string | null;
  last_message_at: string | null;
  messages: number;
  unreadable: number;
  unbound: number;
  last_unreadable: string | null;
};
export type MqttSourceWrite = { code: string; label: string; client_id: string; committed: boolean; problems: string[] };
export type MqttSourceBody = {
  label?: string | null;
  host?: string;
  port?: number | null;
  tls?: boolean;
  topics?: string[];
  layout?: string | MqttLayout;
  credential?: string | null;
  ca_file?: string | null;
  client_id?: string | null;
  discover?: boolean;
  enabled?: boolean;
};
export const mqttApi = {
  sources: () => call<{ sources: MqttSource[]; presets: Record<string, MqttPreset> }>("/api/mqtt-sources"),
  add: (code: string, host: string, body: MqttSourceBody, commit: boolean) =>
    call<MqttSourceWrite>("/api/mqtt-sources", { method: "POST", body: JSON.stringify({ code, host, ...body, commit }) }),
  set: (code: string, body: MqttSourceBody, commit: boolean) =>
    call<MqttSourceWrite>(`/api/mqtt-sources/${encodeURIComponent(code)}`, { method: "POST", body: JSON.stringify({ ...body, commit }) }),
};

// Haystack sources (0.34.0; docs/data-integration.md): servers that keep
// history and answer the open Haystack protocol. Plenum signs in and reads
// the stored history of bound points; it never subscribes and never writes.
export type HaystackSource = {
  code: string;
  label: string;
  uri: string;
  sign_in: "auto" | "haystack" | "station" | "basic";
  credential: string | null; // the login's name, never the login
  ca_file: string | null;
  learn_filter: string;
  group_tag: string;
  every_s: number;
  pause_ms: number;
  enabled: boolean;
  groups: number;
  points: number;
  bound_points: number;
  samples: number;
  refused: number;
  last_refusal: string | null;
  learned_at: string | null;
  learn_asked_at: string | null;
  status: "off" | "no reader" | "connected" | "not connected";
  since: string | null;
  last_error: string | null;
  signed_in_as: string | null;
  server: string | null;
  cycle_at: string | null;
  cycle_s: number | null;
  cycle_points: number | null;
  behind: number;
  requests: number;
  failed: number;
  pause_in_use_ms: number | null;
  learning: boolean;
  learn_error: string | null;
  last_sample_at: string | null;
};
export type HaystackSourceWrite = { code: string; label: string; committed: boolean; problems: string[] };
export type HaystackSourceBody = {
  label?: string | null;
  uri?: string;
  credential?: string;
  sign_in?: string;
  ca_file?: string;
  learn_filter?: string;
  group_tag?: string;
  every_s?: number;
  pause_ms?: number;
  enabled?: boolean;
};
export type HaystackCheck = {
  code: string;
  uri: string;
  connected: boolean;
  signed_in_as: string | null;
  server: Record<string, string>;
  points: { id: string; name: string; group: string; kind: string; unit: string | null; attributes: Record<string, unknown> }[];
  history: { point: string; samples: number; first: string | null; last: string | null } | null;
  problems: string[];
};
export const haystackApi = {
  sources: () => call<{ sources: HaystackSource[] }>("/api/haystack-sources"),
  add: (code: string, uri: string, body: HaystackSourceBody, commit: boolean) =>
    call<HaystackSourceWrite>("/api/haystack-sources", { method: "POST", body: JSON.stringify({ code, ...body, uri, commit }) }),
  set: (code: string, body: HaystackSourceBody, commit: boolean) =>
    call<HaystackSourceWrite>(`/api/haystack-sources/${encodeURIComponent(code)}`, { method: "POST", body: JSON.stringify({ ...body, commit }) }),
  check: (code: string) => call<HaystackCheck>(`/api/haystack-sources/${encodeURIComponent(code)}/check`, { method: "POST" }),
};

// Plenum's own MQTT broker (0.32.0; docs/data-integration.md, Plenum's
// broker): a Mosquitto that Plenum runs. An admin switches it on and gives
// each device a login; a login's password is in the answer that made it,
// once, and nowhere after.
export type BrokerLogin = {
  name: string;
  topics: string[];
  enabled: boolean;
  note: string | null;
  created_at: string | null;
  created_by: string | null;
  connected: boolean;
  clients: number;
  address: string | null;
  last_seen: string | null;
};
export type Broker = {
  enabled: boolean;
  port: number;
  local_port: number;
  tls: boolean;
  cert_file: string | null;
  key_file: string | null;
  status: "off" | "not running" | "running" | "stopped";
  since: string | null;
  error: string | null;
  version: string | null;
  reader_connected: boolean;
  source: string | null;
  logins: BrokerLogin[];
};
export type BrokerWrite = { name: string; topics: string[]; password: string | null; committed: boolean; problems: string[] };
export const brokerApi = {
  get: () => call<Broker>("/api/mqtt-broker"),
  set: (body: { enabled?: boolean; port?: number; local_port?: number; cert_file?: string; key_file?: string }) =>
    call<BrokerWrite>("/api/mqtt-broker", { method: "POST", body: JSON.stringify({ ...body, commit: true }) }),
  addLogin: (name: string, topics: string[] | null, note: string) =>
    call<BrokerWrite>("/api/mqtt-broker/logins", { method: "POST", body: JSON.stringify({ name, topics, note, commit: true }) }),
  setLogin: (name: string, body: { topics?: string[]; enabled?: boolean; note?: string; new_password?: boolean; remove?: boolean }) =>
    call<BrokerWrite>(`/api/mqtt-broker/logins/${encodeURIComponent(name)}`, { method: "POST", body: JSON.stringify({ ...body, commit: true }) }),
  listen: (code: string, label: string, topics: string[] | null, layout: string) =>
    call<MqttSourceWrite>("/api/mqtt-broker/source", { method: "POST", body: JSON.stringify({ code, label, topics, layout, commit: true }) }),
};
