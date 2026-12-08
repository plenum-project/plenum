-- 0045_node_config_sync
--
-- 0.18.0: a node fetches its own driver configs (decisions.md 2026-12-02).
--
-- Until now the configs a node polls from reached it by hand: an export on
-- the Plenum host, a copy, and a script run on the node. The node now asks
-- Plenum for them with its node token (the same one its drivers fetch logins
-- with) and reports back what it stored. What Plenum keeps of that report is
-- here, on the node's row: which revision of its configs the node last
-- applied, when, what went wrong if anything did, and when it last asked.
--
-- A revision is a hash of the configs themselves, so "is the node current"
-- is a comparison and needs no counter that two writers could race on.
--
-- connection.pushed_at keeps its meaning (the device's config is on the
-- node); it is now set by the node's report as well as by a hand export.

alter table acquisition_node
    add column config_revision   text,
    add column config_applied_at timestamptz,
    add column config_checked_at timestamptz,
    add column config_error      text;

comment on column acquisition_node.config_revision is
    'revision of the driver configs the node last applied (a hash; null: never synced)';
comment on column acquisition_node.config_checked_at is
    'when the node last asked Plenum for its configs';
comment on column acquisition_node.config_error is
    'what the node reported going wrong at its last apply; null when it went through';
