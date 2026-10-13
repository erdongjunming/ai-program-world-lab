from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import importlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import threading
import time

import pytest


def test_store_module_exists():
    assert importlib.util.find_spec("world_model_lab.storage") is not None


@pytest.fixture
def task():
    return json.loads(Path("contracts/v1/golden.json").read_text(encoding="utf-8"))["task"]


@pytest.fixture
def store(tmp_path, task):
    cls = importlib.import_module("world_model_lab.storage").SQLiteStore
    instance = cls(str(tmp_path / "runs.sqlite3"))
    instance.create_run("run-001", task, "main-001")
    yield instance
    instance.close()


class CountingRuntime:
    def __init__(self):
        self.calls = 0

    def transition(self, state, action, allowed_ops):
        self.calls += 1
        cls = importlib.import_module("world_model_lab.env.runtime").RegisterRuntime
        return cls().transition(state, action, allowed_ops)


def command(key="cmd-001", revision=0, branch="main-001", action=None, run="run-001"):
    return {
        "schema_version": "1.0.0", "run_id": run, "command_id": key,
        "branch_id": branch, "expected_revision": revision,
        "action": action if action is not None else {"op": "SWAP", "left": 0, "right": 1},
    }


def expect_error(code, function, *args):
    error_cls = importlib.import_module("world_model_lab.contracts").PortError
    with pytest.raises(error_cls) as caught:
        function(*args)
    assert caught.value.code == code


def summary_for(store, task, status="success"):
    observation = store.observe("run-001", "main-001")
    usage = store.usage("run-001")
    violations = [
        {"code": "target_mismatch", "index": target["index"],
         "expected": target["value"], "actual": observation["state"]["registers"][target["index"]]}
        for target in task["goal"]["targets"]
        if observation["state"]["registers"][target["index"]] != target["value"]
    ]
    return {
        "schema_version": "1.0.0", "run_id": "run-001", "task_id": task["task_id"],
        "status": status, "final_observation": observation,
        "final_verification": {
            "schema_version": "1.0.0", "task_id": task["task_id"],
            "state_id": observation["state_id"], "success": not violations, "violations": violations,
        },
        "metrics": {
            **usage, "applied_actions": usage["action_attempts"], "invalid_actions": 0,
            "cache_hits": 0, "provider_calls": 0, "input_tokens": None, "output_tokens": None,
            "wall_ms": 0.0, "provider_ms": 0.0, "cost_amount": None, "cost_currency": None,
        },
        "provenance": {
            "git_commit": "uncommitted", "contract_digest": "sha256:" + "0" * 64,
            "task_set_digest": "sha256:" + "0" * 64, "env_version": "reg4/1.0.0",
            "seed": task["seed"], "provider": None, "model": None,
            "config_digest": "sha256:" + "0" * 64,
        },
    }


def test_create_run_input_and_observation_value_semantics(store, task):
    task["initial"]["registers"][0] = -8
    first = store.observe("run-001", "main-001")
    first["state"]["registers"][1] = -8
    assert store.observe("run-001", "main-001")["state"]["registers"] == [1, 2, 3, 4]
    expect_error("run_exists", store.create_run, "run-001", task, "other")


def test_finish_requires_selected_branch_and_keeps_run_open_on_failure(store, task):
    store.create_snapshot('run-001', 'main-001', 'initial')
    store.fork('run-001', 'initial', 'child')
    store.execute(command(branch='child'), CountingRuntime())
    summary = summary_for(store, task)
    observation = store.observe('run-001', 'child')
    verifier = importlib.import_module('world_model_lab.verification').IndependentVerifier()
    summary['final_observation'] = observation
    summary['final_verification'] = verifier.check(task, observation['state'])
    expect_error('storage_error', store.finish_run, 'run-001', summary)
    assert store.export_run('run-001')['final_summary'] is None
    store.record_control('run-001', 'branch_selected', {'branch_id': 'child'})
    store.finish_run('run-001', summary)
    assert store.export_run('run-001')['final_summary'] == summary


def test_same_command_once_before_and_after_reopen(store, tmp_path):
    runtime = CountingRuntime()
    cmd = command()
    first = store.execute(cmd, runtime)
    saved = deepcopy(first)
    first["after"]["state"]["registers"][0] = -8
    assert store.execute(cmd, runtime) == saved
    assert runtime.calls == 1
    assert store.usage("run-001")["action_attempts"] == 1
    store.close()
    reopened = type(store)(str(tmp_path / "runs.sqlite3"))
    try:
        assert reopened.execute(cmd, runtime) == saved
        assert reopened.observe("run-001", "main-001")["revision"] == 1
        assert runtime.calls == 1
    finally:
        reopened.close()


def test_changed_idempotent_payload_never_overwrites(store):
    runtime = CountingRuntime()
    first = store.execute(command(), runtime)
    expect_error("idempotency_conflict", store.execute,
                 command(action={"op": "SWAP", "left": 0, "right": 2}), runtime)
    assert store.execute(command(), runtime) == first
    assert len(store.export_run("run-001")["commands"]) == 1
    assert runtime.calls == 1


def test_rejected_revision_is_persistent_without_budget(store):
    runtime = CountingRuntime()
    store.execute(command(), runtime)
    rejected = store.execute(command("stale"), runtime)
    assert rejected["disposition"] == "rejected"
    assert rejected["error"]["code"] == "state_conflict"
    assert rejected["attempt_index"] is None
    assert rejected["before"] == rejected["after"]
    store.execute(command("new", 1), runtime)
    assert store.execute(command("stale"), runtime) == rejected
    assert runtime.calls == 2
    assert store.usage("run-001")["action_attempts"] == 2
    assert [c["command_id"] for c in store.export_run("run-001")["commands"]] == ["cmd-001", "stale", "new"]


@pytest.mark.parametrize("action,code", [
    ({"op": "SET", "index": True, "value": 1}, "malformed_action"),
    ({"op": "SWAP", "left": 0, "right": 8}, "invalid_argument"),
    ({"op": "SET", "index": 0, "value": 5}, "action_forbidden"),
])
def test_invalid_attempt_advances_revision_preserves_state(store, action, code):
    runtime = CountingRuntime()
    receipt = store.execute(command(action=action), runtime)
    assert receipt["disposition"] == "invalid"
    assert receipt["error"]["code"] == code
    assert receipt["attempt_index"] == 1
    assert receipt["after"]["revision"] == 1
    assert receipt["before"]["state"] == receipt["after"]["state"]
    assert store.execute(command(action=action), runtime) == receipt
    assert store.usage("run-001")["action_attempts"] == 1


def test_snapshot_and_child_are_independent_and_budget_global(store):
    snapshot = store.create_snapshot("run-001", "main-001", "snap-001")
    child = store.fork("run-001", "snap-001", "child")
    assert child["revision"] == 0
    assert child["state"] == snapshot["observation"]["state"]
    store.execute(command(branch="child"), CountingRuntime())
    child["state"]["registers"][0] = -8
    snapshot["observation"]["state"]["registers"][0] = -8
    exported = store.export_run("run-001")
    assert store.observe("run-001", "main-001")["state"]["registers"] == [1, 2, 3, 4]
    assert exported["snapshots"][0]["observation"]["state"]["registers"] == [1, 2, 3, 4]
    assert next(b for b in exported["branches"] if b["branch_id"] == "child")["parent_snapshot_id"] == "snap-001"
    assert store.usage("run-001")["action_attempts"] == 1


def test_fork_cannot_reset_twenty_consumed_attempts(store):
    store.create_snapshot("run-001", "main-001", "snap-001")
    runtime = CountingRuntime()
    for index in range(20):
        assert store.execute(command(f"cmd-{index}", index), runtime)["attempt_index"] == index + 1
    store.fork("run-001", "snap-001", "restored")
    receipt = store.execute(command("after-budget", branch="restored"), runtime)
    assert receipt["disposition"] == "rejected"
    assert receipt["error"]["code"] == "budget_exhausted"
    assert receipt["attempt_index"] is None
    assert receipt["after"]["revision"] == 0
    assert store.remaining("run-001")["attempts"] == 0
    assert runtime.calls == 20


def test_snapshot_branch_limits_and_cross_run_references(store, task):
    for index in range(64):
        store.create_snapshot("run-001", "main-001", f"snap-{index}")
    expect_error("snapshot_limit", store.create_snapshot, "run-001", "main-001", "overflow")
    for index in range(15):
        store.fork("run-001", "snap-0", f"child-{index}")
    expect_error("branch_limit", store.fork, "run-001", "snap-0", "overflow")
    expect_error("branch_exists", store.fork, "run-001", "snap-0", "child-0")
    store.create_run("other", task, "main")
    expect_error("unknown_snapshot", store.fork, "other", "snap-0", "cross")
    expect_error("unknown_branch", store.observe, "other", "main-001")


def test_all_budget_units_persist_and_events_sum(store, tmp_path):
    assert store.reserve_budget("run-001", "decision_calls", 2)
    assert store.reserve_budget("run-001", "proposal_count", 3)
    assert store.reserve_budget("run-001", "exact_queries", 3000)
    assert store.reserve_budget("run-001", "model_queries", 2000)
    assert not store.reserve_budget("run-001", "exact_queries", 1)
    assert not store.reserve_budget("run-001", "decision_calls", 19)
    assert not store.reserve_budget("run-001", "proposal_count", 99)
    assert not store.reserve_budget("run-001", "proposal_count", 1)
    expected = {"action_attempts": 0, "decision_calls": 2, "proposal_count": 40,
                "exact_queries": 3000, "model_queries": 2000}
    assert store.usage("run-001") == expected
    store.close()
    reopened = type(store)(str(tmp_path / "runs.sqlite3"))
    try:
        assert reopened.usage("run-001") == expected
        exported = reopened.export_run("run-001")
        for kind, count in expected.items():
            assert sum(e["count"] for e in exported["budget_events"] if e["kind"] == kind) == count
        assert [e["event_seq"] for e in exported["budget_events"]] == list(range(1, 6))
        assert reopened.remaining("run-001") == {"attempts": 20, "decisions": 18, "proposals": 0, "plan_evaluations": 0}
    finally:
        reopened.close()


@pytest.mark.parametrize("count", [True, False, 0, -1, 1.5, "1"])
def test_budget_count_must_be_positive_integer(store, count):
    expect_error("invalid_argument", store.reserve_budget, "run-001", "decision_calls", count)
    assert store.usage("run-001")["decision_calls"] == 0


def test_unknown_budget_kind_is_rejected(store):
    expect_error("invalid_argument", store.reserve_budget, "run-001", "action_attempts", 1)


def test_control_events_only_allow_external_kinds_and_owned_branch(store):
    event = store.record_control("run-001", "branch_selected", {"branch_id": "main-001"})
    event["payload"]["branch_id"] = "mutated"
    store.record_control("run-001", "decision_recorded", {"request_id": "request-001"})
    store.record_control("run-001", "provider_usage", {"provider_calls": 1})
    expect_error("unknown_branch", store.record_control, "run-001", "branch_selected", {"branch_id": "foreign"})
    for kind in ["snapshot_created", "branch_created", "run_finished", "run_cancelled", "unknown"]:
        expect_error("invalid_argument", store.record_control, "run-001", kind, {})
    assert store.export_run("run-001")["control_events"][0]["payload"] == {"branch_id": "main-001"}


def test_finish_is_atomic_idempotent_and_closes_all_writes(store, task, tmp_path):
    runtime = CountingRuntime()
    receipt = store.execute(command(), runtime)
    summary = summary_for(store, task)
    expected = deepcopy(summary)
    store.finish_run("run-001", summary)
    store.finish_run("run-001", deepcopy(summary))
    summary["final_observation"]["state"]["registers"][0] = -8
    assert store.export_run("run-001")["final_summary"] == expected
    assert [e["kind"] for e in store.export_run("run-001")["control_events"]] == ["run_finished"]
    expect_error("storage_error", store.finish_run, "run-001", {**expected, "status": "failed"})
    expect_error("run_closed", store.execute, command("new", 1), runtime)
    expect_error("run_closed", store.reserve_budget, "run-001", "decision_calls", 1)
    expect_error("run_closed", store.record_control, "run-001", "provider_usage", {})
    expect_error("run_closed", store.create_snapshot, "run-001", "main-001", "new-snap")
    expect_error("run_closed", store.fork, "run-001", "nonexistent", "child")
    assert store.execute(command(), runtime) == receipt
    expect_error("idempotency_conflict", store.execute, command(action={"op": "SWAP", "left": 2, "right": 3}), runtime)
    store.close()
    reopened = type(store)(str(tmp_path / "runs.sqlite3"))
    try:
        assert reopened.execute(command(), runtime) == receipt
        assert reopened.export_run("run-001")["final_summary"] == expected
    finally:
        reopened.close()


def test_cancelled_finish_records_internal_cancel_event(store, task):
    store.finish_run("run-001", summary_for(store, task, "cancelled"))
    assert [e["kind"] for e in store.export_run("run-001")["control_events"]] == ["run_cancelled"]


def test_finish_rejects_summary_from_wrong_actual_observation(store, task):
    summary = summary_for(store, task, "failed")
    summary["final_observation"]["revision"] = 1
    expect_error("storage_error", store.finish_run, "run-001", summary)
    assert store.export_run("run-001")["final_summary"] is None


def test_transaction_failure_rolls_back_budget_observation_and_command(store):
    class BrokenRuntime:
        def transition(self, state, action, allowed_ops):
            raise sqlite3.OperationalError("injected transaction fault")

    expect_error("storage_error", store.execute, command(), BrokenRuntime())
    assert store.observe("run-001", "main-001")["revision"] == 0
    exported = store.export_run("run-001")
    assert exported["commands"] == []
    assert exported["receipts"] == []
    assert exported["budget_events"] == []
    assert exported["budget"]["action_attempts"] == 0
    assert store.execute(command(), CountingRuntime())["attempt_index"] == 1


def test_sql_write_fault_rolls_back_runtime_result(store, tmp_path):
    database = sqlite3.connect(str(tmp_path / "runs.sqlite3"))
    database.execute("CREATE TRIGGER fail_commands BEFORE INSERT ON commands BEGIN SELECT RAISE(ABORT, 'injected'); END")
    database.commit()
    try:
        expect_error("storage_error", store.execute, command(), CountingRuntime())
        assert store.observe("run-001", "main-001")["revision"] == 0
        assert store.usage("run-001")["action_attempts"] == 0
        assert store.export_run("run-001")["budget_events"] == []
    finally:
        database.execute("DROP TRIGGER fail_commands")
        database.commit()
        database.close()
    assert store.execute(command(), CountingRuntime())["attempt_index"] == 1


def test_two_connections_only_one_expected_revision_applies(store, tmp_path):
    other = type(store)(str(tmp_path / "runs.sqlite3"))
    barrier = threading.Barrier(2)

    def attempt(instance, key):
        barrier.wait()
        return instance.execute(command(key), CountingRuntime())

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            left = executor.submit(attempt, store, "writer-left")
            right = executor.submit(attempt, other, "writer-right")
            receipts = [left.result(), right.result()]
        assert sorted(r["disposition"] for r in receipts) == ["applied", "rejected"]
        assert next(r for r in receipts if r["disposition"] == "rejected")["error"]["code"] == "state_conflict"
        assert store.usage("run-001")["action_attempts"] == 1
    finally:
        other.close()


def test_busy_lock_has_bounded_wait_and_no_partial_record(store, tmp_path):
    locker = sqlite3.connect(str(tmp_path / "runs.sqlite3"))
    locker.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    try:
        expect_error("storage_error", store.execute, command(), CountingRuntime())
        assert time.monotonic() - started < 2.5
    finally:
        locker.rollback()
        locker.close()
    assert store.usage("run-001")["action_attempts"] == 0


def test_unknown_objects_do_not_create_receipts(store):
    runtime = CountingRuntime()
    expect_error("unknown_run", store.execute, command(run="missing"), runtime)
    expect_error("unknown_branch", store.execute, command(branch="missing"), runtime)
    expect_error("unknown_run", store.observe, "missing", "main-001")
    assert runtime.calls == 0
    assert store.export_run("run-001")["commands"] == []


def test_corrupt_database_is_not_deleted_or_rebuilt(tmp_path):
    path = tmp_path / "broken.sqlite3"
    original = b"this is not sqlite data"
    path.write_bytes(original)
    cls = importlib.import_module("world_model_lab.storage").SQLiteStore
    expect_error("storage_error", cls, str(path))
    assert path.read_bytes() == original


def test_close_is_idempotent_and_closed_connection_fails(store):
    store.close()
    store.close()
    expect_error("storage_error", store.observe, "run-001", "main-001")


def test_equivalent_key_order_has_same_command_identity(store):
    runtime = CountingRuntime()
    first = store.execute(command(), runtime)
    reordered = dict(reversed(list(command().items())))
    reordered["action"] = {"right": 1, "left": 0, "op": "SWAP"}
    assert store.execute(reordered, runtime) == first
    assert runtime.calls == 1


def test_same_key_concurrent_retry_calls_runtime_once(store, tmp_path):
    other = type(store)(str(tmp_path / "runs.sqlite3"))
    runtime = CountingRuntime()
    barrier = threading.Barrier(2)

    def attempt(instance):
        barrier.wait()
        return instance.execute(command(), runtime)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(attempt, store)
            second = executor.submit(attempt, other)
            assert first.result() == second.result()
        assert runtime.calls == 1
        assert len(store.export_run("run-001")["commands"]) == 1
    finally:
        other.close()


def test_command_key_is_scoped_to_run(store, task):
    store.create_run("other", task, "main-001")
    runtime = CountingRuntime()
    assert store.execute(command(), runtime)["attempt_index"] == 1
    assert store.execute(command(run="other"), runtime)["attempt_index"] == 1
    assert runtime.calls == 2


def test_export_is_valid_complete_and_detached(store):
    contracts = importlib.import_module("world_model_lab.contracts")
    store.create_snapshot("run-001", "main-001", "snap-001")
    store.fork("run-001", "snap-001", "child")
    store.execute(command(branch="child"), CountingRuntime())
    store.reserve_budget("run-001", "decision_calls", 1)
    exported = store.export_run("run-001")
    contracts.validate_object("RunExport", exported)
    assert exported["final_summary"] is None
    assert [e["kind"] for e in exported["control_events"]] == ["snapshot_created", "branch_created"]
    assert exported["control_events"][1]["payload"]["source_branch_id"] == "main-001"
    exported["task"]["initial"]["registers"][0] = -8
    exported["commands"][0]["action"]["left"] = 3
    exported["budget_events"][0]["count"] = 100
    fresh = store.export_run("run-001")
    assert fresh["task"]["initial"]["registers"][0] == 1
    assert fresh["commands"][0]["action"]["left"] == 0
    assert fresh["budget_events"][0]["count"] == 1


def test_duplicate_snapshot_id_preserves_original(store):
    saved = store.create_snapshot("run-001", "main-001", "snap-001")
    store.execute(command(), CountingRuntime())
    expect_error("storage_error", store.create_snapshot, "run-001", "main-001", "snap-001")
    exported = store.export_run("run-001")
    assert exported["snapshots"] == [saved]
    assert [e["kind"] for e in exported["control_events"]] == ["snapshot_created"]


def test_finish_sql_failure_does_not_close_run_or_store_summary(store, task, tmp_path):
    database = sqlite3.connect(str(tmp_path / "runs.sqlite3"))
    database.execute("CREATE TRIGGER fail_finish BEFORE INSERT ON control_events BEGIN SELECT RAISE(ABORT, 'injected'); END")
    database.commit()
    try:
        expect_error("storage_error", store.finish_run, "run-001", summary_for(store, task, "failed"))
        assert store.export_run("run-001")["final_summary"] is None
        assert store.export_run("run-001")["control_events"] == []
    finally:
        database.execute("DROP TRIGGER fail_finish")
        database.commit()
        database.close()
    assert store.execute(command(), CountingRuntime())["disposition"] == "applied"


def test_persisted_invalid_receipt_survives_reopen(store, tmp_path):
    runtime = CountingRuntime()
    cmd = command(action={"op": "SWAP", "left": 0, "right": 8})
    first = store.execute(cmd, runtime)
    store.close()
    reopened = type(store)(str(tmp_path / "runs.sqlite3"))
    try:
        assert reopened.execute(cmd, runtime) == first
        assert reopened.observe("run-001", "main-001")["revision"] == 1
        assert reopened.usage("run-001")["action_attempts"] == 1
        assert runtime.calls == 1
    finally:
        reopened.close()


@pytest.mark.parametrize("kind", [None, [], {}])
def test_non_string_budget_kind_uses_public_error(store, kind):
    expect_error("invalid_argument", store.reserve_budget, "run-001", kind, 1)


@pytest.mark.parametrize("kind", [None, [], {}])
def test_non_string_control_kind_uses_public_error(store, kind):
    expect_error("invalid_argument", store.record_control, "run-001", kind, {})


def test_versioned_database_with_missing_tables_fails_on_open(tmp_path):
    path = tmp_path / "incomplete.sqlite3"
    database = sqlite3.connect(str(path))
    database.execute("PRAGMA user_version = 1")
    database.close()
    cls = importlib.import_module("world_model_lab.storage").SQLiteStore
    expect_error("storage_error", cls, str(path))
