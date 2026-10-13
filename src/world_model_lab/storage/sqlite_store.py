from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import sqlite3
from threading import RLock
from typing import Iterator, Literal, cast

from world_model_lab.contracts import (
    BranchRecord, BudgetEvent, BudgetKind, BudgetRemaining, BudgetUsage, Command,
    ControlEvent, ErrorCode, JsonValue, Observation, PortError, RunExport,
    RunSummary, RuntimePort, Snapshot, State, StepReceipt, Task,
    canonical_json, parse_json, state_id, validate_object, validate_task,
)

from .migrations import migrate


_BudgetField = Literal[
    "action_attempts", "decision_calls", "proposal_count", "exact_queries", "model_queries"
]
_ControlKind = Literal[
    "snapshot_created", "branch_created", "branch_selected", "decision_recorded",
    "provider_usage", "run_finished", "run_cancelled"
]
_BUDGET_KINDS = {"decision_calls", "proposal_count", "exact_queries", "model_queries"}
_EXTERNAL_CONTROL_KINDS = {"branch_selected", "decision_recorded", "provider_usage"}


def _json(value: object) -> str:
    return canonical_json(cast(JsonValue, value))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(name: str, value: object) -> object:
    if not isinstance(value, str):
        raise PortError("storage_error", f"Corrupt persisted {name}")
    try:
        result = parse_json(value)
        validate_object(name, result)
        if name == "Task":
            validate_task(cast(Task, result))
        return result
    except PortError as error:
        raise PortError("storage_error", f"Invalid persisted {name}: {error.message}") from error


def _observation(branch_id: str, revision: int, state: State) -> Observation:
    return {
        "branch_id": branch_id, "revision": revision,
        "state_id": state_id(state), "state": deepcopy(state),
    }


class SQLiteStore:
    """Run-local facts and budgets committed together in bounded SQLite transactions."""

    def __init__(self, db_path: str) -> None:
        self._lock = RLock()
        self._closed = False
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                db_path, timeout=1.0, isolation_level=None, check_same_thread=False
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 1000")
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise PortError("storage_error", "SQLite integrity check failed")
            connection.execute("PRAGMA journal_mode = WAL")
            migrate(connection)
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise PortError("storage_error", "SQLite foreign key integrity check failed")
            self._connection = connection
        except (sqlite3.Error, PortError) as error:
            if connection is not None:
                connection.close()
            if isinstance(error, PortError):
                raise
            raise PortError("storage_error", f"Cannot open SQLite database: {error}") from error

    @contextmanager
    def _transaction(self, *, write: bool = True) -> Iterator[None]:
        with self._lock:
            if self._closed:
                raise PortError("storage_error", "Store connection is closed")
            try:
                self._connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield
                self._connection.commit()
            except BaseException as error:
                if self._connection.in_transaction:
                    self._connection.rollback()
                if isinstance(error, PortError) or not isinstance(error, Exception):
                    raise
                raise PortError("storage_error", f"SQLite transaction failed: {error}") from error

    def _run(self, run_id: str, *, open_run: bool = False) -> sqlite3.Row:
        row = self._connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise PortError("unknown_run", f"Unknown run: {run_id}")
        result = cast(sqlite3.Row, row)
        if open_run and result["status"] != "running":
            raise PortError("run_closed", f"Run is finished: {run_id}")
        return result

    def _observe(self, run_id: str, branch_id: str) -> Observation:
        row = self._connection.execute(
            "SELECT observation_json FROM branches WHERE run_id = ? AND branch_id = ?",
            (run_id, branch_id),
        ).fetchone()
        if row is None:
            raise PortError("unknown_branch", f"Unknown branch in run {run_id}: {branch_id}")
        observation = cast(Observation, _load("Observation", row["observation_json"]))
        if observation["branch_id"] != branch_id or observation["state_id"] != state_id(observation["state"]):
            raise PortError("storage_error", "Persisted observation identity is inconsistent")
        return observation

    @staticmethod
    def _usage(row: sqlite3.Row) -> BudgetUsage:
        return {
            "action_attempts": cast(int, row["action_attempts"]),
            "decision_calls": cast(int, row["decision_calls"]),
            "proposal_count": cast(int, row["proposal_count"]),
            "exact_queries": cast(int, row["exact_queries"]),
            "model_queries": cast(int, row["model_queries"]),
        }

    def _consume(self, run_id: str, kind: _BudgetField, count: int) -> None:
        # The column comes only from the closed internal budget-field set.
        self._connection.execute(
            f"UPDATE runs SET {kind} = {kind} + ? WHERE run_id = ?", (count, run_id)
        )
        seq = self._connection.execute(
            "SELECT COALESCE(MAX(event_seq), 0) + 1 FROM budget_events WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        self._connection.execute(
            "INSERT INTO budget_events (run_id, event_seq, kind, count, created_utc) VALUES (?, ?, ?, ?, ?)",
            (run_id, seq, kind, count, _utc_now()),
        )

    def _control(self, run_id: str, kind: _ControlKind, payload: dict[str, JsonValue]) -> ControlEvent:
        seq = cast(int, self._connection.execute(
            "SELECT COALESCE(MAX(event_seq), 0) + 1 FROM control_events WHERE run_id = ?", (run_id,)
        ).fetchone()[0])
        event: ControlEvent = {"event_seq": seq, "kind": kind, "payload": deepcopy(payload)}
        validate_object("ControlEvent", event)
        self._connection.execute(
            "INSERT INTO control_events (run_id, event_seq, event_json, created_utc) VALUES (?, ?, ?, ?)",
            (run_id, seq, _json(event), _utc_now()),
        )
        return event

    def create_run(self, run_id: str, task: Task, branch_id: str) -> Observation:
        validate_object("Id", run_id)
        validate_object("Id", branch_id)
        validate_task(task)
        task = deepcopy(task)
        observation = _observation(branch_id, 0, task["initial"])
        with self._transaction():
            if self._connection.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone():
                raise PortError("run_exists", f"Run already exists: {run_id}")
            self._connection.execute(
                "INSERT INTO runs (run_id, task_json, initial_branch_id, status, created_utc) VALUES (?, ?, ?, 'running', ?)",
                (run_id, _json(task), branch_id, _utc_now()),
            )
            self._connection.execute(
                "INSERT INTO branches (run_id, branch_id, branch_seq, observation_json, created_utc) VALUES (?, ?, 1, ?, ?)",
                (run_id, branch_id, _json(observation), _utc_now()),
            )
        return observation

    def observe(self, run_id: str, branch_id: str) -> Observation:
        with self._transaction(write=False):
            self._run(run_id)
            return self._observe(run_id, branch_id)

    def execute(self, command: Command, runtime: RuntimePort) -> StepReceipt:
        validate_object("Command", command)
        command = deepcopy(command)
        command_json = _json(command)
        command_digest = "sha256:" + hashlib.sha256(command_json.encode("utf-8")).hexdigest()
        run_id = command["run_id"]
        with self._transaction():
            duplicate = self._connection.execute(
                "SELECT command_digest, command_json, receipt_json FROM commands WHERE run_id = ? AND command_id = ?",
                (run_id, command["command_id"]),
            ).fetchone()
            if duplicate is not None:
                if duplicate["command_digest"] != command_digest or duplicate["command_json"] != command_json:
                    raise PortError("idempotency_conflict", "Command key was used with a different payload")
                return cast(StepReceipt, _load("StepReceipt", duplicate["receipt_json"]))
            row = self._run(run_id, open_run=True)
            before = self._observe(run_id, command["branch_id"])
            task = cast(Task, _load("Task", row["task_json"]))
            receipt: StepReceipt = {
                "schema_version": "1.0.0", "run_id": run_id,
                "command_id": command["command_id"], "disposition": "rejected",
                "attempt_index": None, "before": deepcopy(before), "after": deepcopy(before), "error": None,
            }
            rejection: ErrorCode | None = None
            if command["expected_revision"] != before["revision"]:
                rejection = "state_conflict"
            elif row["action_attempts"] >= task["max_attempts"]:
                rejection = "budget_exhausted"
            if rejection is not None:
                receipt["error"] = {"code": rejection, "message": "Revision conflict" if rejection == "state_conflict" else "Action budget exhausted"}
            else:
                attempt_index = cast(int, row["action_attempts"]) + 1
                self._consume(run_id, "action_attempts", 1)
                result = runtime.transition(deepcopy(before["state"]), deepcopy(command["action"]), deepcopy(task["allowed_ops"]))
                try:
                    validate_object("TransitionResult", result)
                except PortError as error:
                    raise PortError("audit_failed", "Runtime returned an invalid transition: " + error.message) from error
                if result["before"] != before["state"]:
                    raise PortError("storage_error", "Runtime returned an inconsistent before state")
                if (result["accepted"] and result["error"] is not None) or (
                    not result["accepted"] and (result["error"] is None or result["after"] != before["state"])
                ):
                    raise PortError("storage_error", "Runtime returned an inconsistent acceptance result")
                after = _observation(command["branch_id"], before["revision"] + 1, result["after"])
                receipt.update({
                    "disposition": "applied" if result["accepted"] else "invalid",
                    "attempt_index": attempt_index, "after": after, "error": deepcopy(result["error"]),
                })
                self._connection.execute(
                    "UPDATE branches SET observation_json = ? WHERE run_id = ? AND branch_id = ?",
                    (_json(after), run_id, command["branch_id"]),
                )
            seq = self._connection.execute(
                "SELECT COALESCE(MAX(command_seq), 0) + 1 FROM commands WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
            validate_object("StepReceipt", receipt)
            self._connection.execute(
                """INSERT INTO commands (
                    run_id, command_id, command_seq, branch_id, command_digest, command_json, receipt_json, created_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, command["command_id"], seq, command["branch_id"], command_digest, command_json, _json(receipt), _utc_now()),
            )
            return deepcopy(receipt)

    def create_snapshot(self, run_id: str, branch_id: str, snapshot_id: str) -> Snapshot:
        validate_object("Id", snapshot_id)
        with self._transaction():
            self._run(run_id, open_run=True)
            observation = self._observe(run_id, branch_id)
            count = cast(int, self._connection.execute(
                "SELECT COUNT(*) FROM snapshots WHERE run_id = ?", (run_id,)
            ).fetchone()[0])
            if count >= 64:
                raise PortError("snapshot_limit", "Run snapshot limit is 64")
            snapshot: Snapshot = {
                "schema_version": "1.0.0", "snapshot_id": snapshot_id,
                "run_id": run_id, "observation": observation,
            }
            self._connection.execute(
                "INSERT INTO snapshots (run_id, snapshot_id, snapshot_seq, branch_id, snapshot_json, created_utc) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, snapshot_id, count + 1, branch_id, _json(snapshot), _utc_now()),
            )
            self._control(run_id, "snapshot_created", {"snapshot_id": snapshot_id, "branch_id": branch_id})
            return snapshot

    def fork(self, run_id: str, snapshot_id: str, branch_id: str) -> Observation:
        validate_object("Id", branch_id)
        with self._transaction():
            self._run(run_id, open_run=True)
            if self._connection.execute(
                "SELECT 1 FROM branches WHERE run_id = ? AND branch_id = ?", (run_id, branch_id)
            ).fetchone():
                raise PortError("branch_exists", f"Branch already exists: {branch_id}")
            row = self._connection.execute(
                "SELECT snapshot_json FROM snapshots WHERE run_id = ? AND snapshot_id = ?", (run_id, snapshot_id)
            ).fetchone()
            if row is None:
                raise PortError("unknown_snapshot", f"Unknown snapshot in run {run_id}: {snapshot_id}")
            snapshot = cast(Snapshot, _load("Snapshot", row["snapshot_json"]))
            count = cast(int, self._connection.execute(
                "SELECT COUNT(*) FROM branches WHERE run_id = ?", (run_id,)
            ).fetchone()[0])
            if count >= 16:
                raise PortError("branch_limit", "Run branch limit is 16")
            observation = _observation(branch_id, 0, snapshot["observation"]["state"])
            self._connection.execute(
                """INSERT INTO branches (
                    run_id, branch_id, branch_seq, parent_snapshot_id, source_branch_id, observation_json, created_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run_id, branch_id, count + 1, snapshot_id, snapshot["observation"]["branch_id"], _json(observation), _utc_now()),
            )
            self._control(run_id, "branch_created", {
                "branch_id": branch_id, "snapshot_id": snapshot_id,
                "source_branch_id": snapshot["observation"]["branch_id"],
            })
            return observation

    def usage(self, run_id: str) -> BudgetUsage:
        with self._transaction(write=False):
            return self._usage(self._run(run_id))

    def remaining(self, run_id: str) -> BudgetRemaining:
        with self._transaction(write=False):
            row = self._run(run_id)
            task = cast(Task, _load("Task", row["task_json"]))
            budget = self._usage(row)
            return {
                "attempts": task["max_attempts"] - budget["action_attempts"],
                "decisions": task["max_decisions"] - budget["decision_calls"],
                "proposals": task["max_proposals"] - budget["proposal_count"],
                "plan_evaluations": task["max_plan_evaluations"] - budget["exact_queries"] - budget["model_queries"],
            }

    def reserve_budget(self, run_id: str, kind: BudgetKind, count: int) -> bool:
        if type(kind) is not str or kind not in _BUDGET_KINDS or type(count) is not int or count <= 0:
            raise PortError("invalid_argument", "Budget kind must be reservable and count a positive integer")
        with self._transaction():
            row = self._run(run_id, open_run=True)
            task = cast(Task, _load("Task", row["task_json"]))
            budget = self._usage(row)
            if kind == "decision_calls":
                available = task["max_decisions"] - budget["decision_calls"]
            elif kind == "proposal_count":
                available = task["max_proposals"] - budget["proposal_count"]
            else:
                available = task["max_plan_evaluations"] - budget["exact_queries"] - budget["model_queries"]
            if count > available:
                if kind == "proposal_count" and available > 0:
                    self._consume(run_id, kind, available)
                return False
            self._consume(run_id, kind, count)
            return True

    def record_control(self, run_id: str, kind: str, payload: dict[str, JsonValue]) -> ControlEvent:
        if type(kind) is not str or kind not in _EXTERNAL_CONTROL_KINDS:
            raise PortError("invalid_argument", "Control kind is not externally recordable")
        with self._transaction():
            self._run(run_id, open_run=True)
            if kind == "branch_selected":
                branch_id = payload.get("branch_id")
                validate_object("Id", branch_id)
                self._observe(run_id, cast(str, branch_id))
            return self._control(run_id, cast(_ControlKind, kind), payload)

    def export_run(self, run_id: str) -> RunExport:
        with self._transaction(write=False):
            row = self._run(run_id)
            branches: list[BranchRecord] = []
            for branch in self._connection.execute(
                "SELECT branch_id, parent_snapshot_id, observation_json FROM branches WHERE run_id = ? ORDER BY branch_seq", (run_id,)
            ):
                branches.append({
                    "branch_id": cast(str, branch["branch_id"]),
                    "parent_snapshot_id": cast(str | None, branch["parent_snapshot_id"]),
                    "latest": cast(Observation, _load("Observation", branch["observation_json"])),
                })
            snapshots = [cast(Snapshot, _load("Snapshot", item["snapshot_json"])) for item in self._connection.execute(
                "SELECT snapshot_json FROM snapshots WHERE run_id = ? ORDER BY snapshot_seq", (run_id,)
            )]
            commands: list[Command] = []
            receipts: list[StepReceipt] = []
            for item in self._connection.execute(
                "SELECT command_json, receipt_json FROM commands WHERE run_id = ? ORDER BY command_seq", (run_id,)
            ):
                commands.append(cast(Command, _load("Command", item["command_json"])))
                receipts.append(cast(StepReceipt, _load("StepReceipt", item["receipt_json"])))
            budget_events: list[BudgetEvent] = [{
                "event_seq": cast(int, item["event_seq"]), "kind": cast(_BudgetField, item["kind"]), "count": cast(int, item["count"]),
            } for item in self._connection.execute(
                "SELECT event_seq, kind, count FROM budget_events WHERE run_id = ? ORDER BY event_seq", (run_id,)
            )]
            control_events = [cast(ControlEvent, _load("ControlEvent", item["event_json"])) for item in self._connection.execute(
                "SELECT event_json FROM control_events WHERE run_id = ? ORDER BY event_seq", (run_id,)
            )]
            return {
                "schema_version": "1.0.0", "run_id": run_id,
                "task": cast(Task, _load("Task", row["task_json"])),
                "initial_branch_id": cast(str, row["initial_branch_id"]),
                "branches": branches, "snapshots": snapshots, "commands": commands,
                "receipts": receipts, "budget": self._usage(row), "budget_events": budget_events,
                "control_events": control_events,
                "final_summary": None if row["final_summary_json"] is None else cast(RunSummary, _load("RunSummary", row["final_summary_json"])),
            }

    def finish_run(self, run_id: str, summary: RunSummary) -> None:
        validate_object("RunSummary", summary)
        summary = deepcopy(summary)
        summary_json = _json(summary)
        with self._transaction():
            row = self._run(run_id)
            if row["final_summary_json"] is not None:
                if row["final_summary_json"] == summary_json:
                    return
                raise PortError("storage_error", "Finished run summary cannot be replaced")
            task = cast(Task, _load("Task", row["task_json"]))
            active_branch = cast(str, row["initial_branch_id"])
            for event_row in self._connection.execute(
                "SELECT event_json FROM control_events WHERE run_id = ? ORDER BY event_seq", (run_id,)
            ):
                event = cast(ControlEvent, _load("ControlEvent", event_row["event_json"]))
                if event["kind"] == "branch_selected":
                    active_branch = cast(str, event["payload"]["branch_id"])
            actual = self._observe(run_id, active_branch)
            if (
                summary["run_id"] != run_id or summary["task_id"] != task["task_id"]
                or summary["final_verification"]["task_id"] != task["task_id"]
                or summary["final_observation"] != actual
                or summary["final_verification"]["state_id"] != actual["state_id"]
            ):
                raise PortError("storage_error", "Final summary does not identify the stored final observation")
            self._connection.execute(
                "UPDATE runs SET status = 'finished', final_summary_json = ? WHERE run_id = ?", (summary_json, run_id)
            )
            self._control(run_id, "run_cancelled" if summary["status"] == "cancelled" else "run_finished", {"status": summary["status"]})

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                try:
                    self._connection.close()
                except sqlite3.Error as error:
                    raise PortError("storage_error", f"Cannot close store: {error}") from error
                self._closed = True
