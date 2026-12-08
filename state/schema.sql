-- AI-Native Personal Engineering OS v2.6 — SQLite 3 Event & Rule Ledger Schema

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    source TEXT NOT NULL CHECK (source IN ('hook', 'wrapper', 'manual')),
    agent_name TEXT NOT NULL DEFAULT 'manual',
    host_os TEXT NOT NULL DEFAULT 'linux',
    project_name TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    git_branch TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'normal' CHECK (severity IN ('normal', 'invariant')),
    error_summary TEXT NOT NULL,
    bad_snippet TEXT NOT NULL DEFAULT '',
    good_snippet TEXT NOT NULL DEFAULT '',
    trace_path TEXT NOT NULL DEFAULT '',
    curation_state TEXT NOT NULL DEFAULT 'open' CHECK (curation_state IN ('open', 'staged', 'promoted', 'expired'))
);

CREATE INDEX IF NOT EXISTS idx_events_window
    ON events (curation_state, created_at, fingerprint);

CREATE INDEX IF NOT EXISTS idx_events_project
    ON events (project_id, curation_state, created_at);

CREATE TABLE IF NOT EXISTS rule_registry (
    rule_id TEXT PRIMARY KEY,
    tier_type TEXT NOT NULL CHECK (tier_type IN ('soft_rule', 'hard_gate')),
    target_file TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '',
    project_path TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'global',
    valid_from TEXT NOT NULL DEFAULT (date('now')),
    valid_until TEXT DEFAULT '',
    delete_cond TEXT NOT NULL DEFAULT '',
    pr_branch TEXT NOT NULL DEFAULT ''
);

CREATE VIEW IF NOT EXISTS v_promotion_candidates AS
SELECT
    fingerprint,
    CASE
        WHEN MAX(CASE WHEN severity = 'invariant' THEN 1 ELSE 0 END) = 1 THEN 'invariant'
        ELSE 'normal'
    END AS max_severity,
    COUNT(DISTINCT session_id || '::' || git_branch) AS distinct_hits,
    COUNT(DISTINCT NULLIF(project_id, '')) AS project_spread,
    COALESCE(GROUP_CONCAT(DISTINCT NULLIF(project_id, '')), '') AS project_ids,
    GROUP_CONCAT(DISTINCT agent_name) AS agents_involved,
    GROUP_CONCAT(DISTINCT host_os) AS os_involved,
    MAX(error_summary) AS sample_summary,
    COALESCE(GROUP_CONCAT(DISTINCT NULLIF(trace_path, '')), '') AS trace_paths,
    MAX(created_at) AS last_seen_at
FROM events
WHERE curation_state = 'open'
  AND created_at >= datetime('now', '-90 days')
GROUP BY fingerprint
    HAVING distinct_hits >= 2
        OR max_severity = 'invariant';

CREATE TABLE IF NOT EXISTS efficiency_watermarks (
    project_id TEXT PRIMARY KEY,
    last_audited_pr INTEGER NOT NULL DEFAULT 0,
    last_audited_sha TEXT NOT NULL DEFAULT '',
    last_audited_at TEXT NOT NULL DEFAULT '',
    last_pr_count INTEGER NOT NULL DEFAULT 0,
    suppressed_until TEXT NOT NULL DEFAULT '',
    suppress_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
