from __future__ import annotations

import sqlite3

from world_model_lab.contracts import PortError


SCHEMA_VERSION = 1
_REQUIRED_TABLES = {"runs", "branches", "snapshots", "commands", "control_events", "budget_events"}

_STATEMENTS = (
    """CREATE TABLE runs (
        run_id TEXT PRIMARY KEY,
        task_json TEXT NOT NULL,
        initial_branch_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('running', 'finished')),
        final_summary_json TEXT,
        action_attempts INTEGER NOT NULL DEFAULT 0 CHECK (action_attempts >= 0),
        decision_calls INTEGER NOT NULL DEFAULT 0 CHECK (decision_calls >= 0),
        proposal_count INTEGER NOT NULL DEFAULT 0 CHECK (proposal_count >= 0),
        exact_queries INTEGER NOT NULL DEFAULT 0 CHECK (exact_queries >= 0),
        model_queries INTEGER NOT NULL DEFAULT 0 CHECK (model_queries >= 0),
        created_utc TEXT NOT NULL
    )""",
    """CREATE TABLE branches (
        run_id TEXT NOT NULL REFERENCES runs(run_id),
        branch_id TEXT NOT NULL,
        branch_seq INTEGER NOT NULL,
        parent_snapshot_id TEXT,
        source_branch_id TEXT,
        observation_json TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        PRIMARY KEY (run_id, branch_id),
        UNIQUE (run_id, branch_seq),
        FOREIGN KEY (run_id, parent_snapshot_id) REFERENCES snapshots(run_id, snapshot_id),
        FOREIGN KEY (run_id, source_branch_id) REFERENCES branches(run_id, branch_id)
    )""",
    """CREATE TABLE snapshots (
        run_id TEXT NOT NULL REFERENCES runs(run_id),
        snapshot_id TEXT NOT NULL,
        snapshot_seq INTEGER NOT NULL,
        branch_id TEXT NOT NULL,
        snapshot_json TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        PRIMARY KEY (run_id, snapshot_id),
        UNIQUE (run_id, snapshot_seq),
        FOREIGN KEY (run_id, branch_id) REFERENCES branches(run_id, branch_id)
    )""",
    """CREATE TABLE commands (
        run_id TEXT NOT NULL REFERENCES runs(run_id),
        command_id TEXT NOT NULL,
        command_seq INTEGER NOT NULL,
        branch_id TEXT NOT NULL,
        command_digest TEXT NOT NULL,
        command_json TEXT NOT NULL,
        receipt_json TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        PRIMARY KEY (run_id, command_id),
        UNIQUE (run_id, command_seq),
        FOREIGN KEY (run_id, branch_id) REFERENCES branches(run_id, branch_id)
    )""",
    """CREATE TABLE control_events (
        run_id TEXT NOT NULL REFERENCES runs(run_id),
        event_seq INTEGER NOT NULL,
        event_json TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        PRIMARY KEY (run_id, event_seq)
    )""",
    """CREATE TABLE budget_events (
        run_id TEXT NOT NULL REFERENCES runs(run_id),
        event_seq INTEGER NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN (
            'action_attempts', 'decision_calls', 'proposal_count', 'exact_queries', 'model_queries'
        )),
        count INTEGER NOT NULL CHECK (count > 0),
        created_utc TEXT NOT NULL,
        PRIMARY KEY (run_id, event_seq)
    )""",
)


def migrate(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not _REQUIRED_TABLES.issubset(names):
            raise PortError("storage_error", "Versioned database is missing required store tables")
        return
    if version != 0:
        raise PortError("storage_error", f"Unsupported database migration version: {version}")
    existing = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    if existing:
        raise PortError("storage_error", "Unversioned database contains existing tables")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for statement in _STATEMENTS:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
