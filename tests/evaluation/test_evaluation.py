from copy import deepcopy
import importlib
import json
from pathlib import Path

import pytest

from world_model_lab.contracts import PortError, contract_digest, state_id
from world_model_lab.env import RegisterRuntime
from world_model_lab.storage import SQLiteStore
from world_model_lab.verification import IndependentVerifier


ROOT = Path(__file__).resolve().parents[2]
TASK = json.loads((ROOT / "contracts/v1/golden.json").read_text(encoding="utf-8"))["task"]


def evaluator(orchestrators=None):
    cls = importlib.import_module("world_model_lab.evaluation").EvaluationRunner
    return cls({} if orchestrators is None else orchestrators, RegisterRuntime(), IndependentVerifier())


def config(run_id="run-001", planner="heuristic"):
    return {"run_id": run_id, "task": deepcopy(TASK), "planner_name": planner, "run_timeout_ms": 30000, "provider_timeout_ms": 1000, "max_provider_calls": 0, "max_api_cost": None, "cost_currency": None}


def command(key="cmd-1", branch="main", revision=0, action=None):
    return {"schema_version": "1.0.0", "run_id": "run-001", "command_id": key, "branch_id": branch, "expected_revision": revision, "action": {"op": "SWAP", "left": 0, "right": 1} if action is None else action}


def finish_summary(store, status="success", branch="main"):
    observation = store.observe("run-001", branch)
    exported = store.export_run("run-001")
    return {"schema_version": "1.0.0", "run_id": "run-001", "task_id": TASK["task_id"], "status": status, "final_observation": observation, "final_verification": IndependentVerifier().check(TASK, observation["state"]), "metrics": {**store.usage("run-001"), "applied_actions": sum(r["disposition"] == "applied" for r in exported["receipts"]), "invalid_actions": sum(r["disposition"] == "invalid" for r in exported["receipts"]), "cache_hits": 0, "provider_calls": 0, "input_tokens": 0, "output_tokens": 0, "wall_ms": 10.0, "provider_ms": 0.0, "cost_amount": 0.0, "cost_currency": None}, "provenance": {"git_commit": "uncommitted", "contract_digest": contract_digest(), "task_set_digest": "sha256:" + "0" * 64, "env_version": "reg4/1.0.0", "seed": 42, "provider": None, "model": None, "config_digest": "sha256:" + "0" * 64}}


@pytest.fixture
def exported():
    store = SQLiteStore(":memory:")
    try:
        store.create_run("run-001", deepcopy(TASK), "main")
        store.create_snapshot("run-001", "main", "initial")
        store.execute(command(), RegisterRuntime())
        store.execute(command(), RegisterRuntime())
        store.execute(command("stale"), RegisterRuntime())
        store.create_snapshot("run-001", "main", "solved")
        store.fork("run-001", "initial", "child")
        store.execute(command("child-step", "child", 0, {"op": "SWAP", "left": 2, "right": 3}), RegisterRuntime())
        store.execute(command("bad-step", "child", 1, {"op": "SWAP", "left": True, "right": 0}), RegisterRuntime())
        store.reserve_budget("run-001", "decision_calls", 2)
        store.reserve_budget("run-001", "proposal_count", 3)
        store.reserve_budget("run-001", "exact_queries", 4)
        store.record_control("run-001", "branch_selected", {"branch_id": "main"})
        store.finish_run("run-001", finish_summary(store))
        return store.export_run("run-001")
    finally:
        store.close()


def test_real_branch_snapshot_invalid_rejected_and_finished_export_replays(exported):
    original = deepcopy(exported)
    assert evaluator().replay(exported) == {"valid": True, "violations": []}
    assert exported == original


@pytest.mark.parametrize("kind", ["register", "disposition", "attempt_index", "before_revision", "command_branch", "command_revision", "duplicate_command", "budget", "budget_event", "budget_sequence", "snapshot", "snapshot_revision", "snapshot_run", "missing_snapshot_control", "branch_parent", "branch_latest", "branch_cycle", "branch_source_control", "missing_branch_control", "final_verification", "final_branch", "final_metrics", "finished_event"])
def test_tampered_export_is_rejected(exported, kind):
    broken = deepcopy(exported)
    if kind == "register":
        broken["receipts"][0]["after"]["state"]["registers"][0] = -8
        broken["receipts"][0]["after"]["state_id"] = state_id(broken["receipts"][0]["after"]["state"])
    elif kind == "disposition":
        broken["receipts"][0]["disposition"] = "invalid"
    elif kind == "attempt_index":
        broken["receipts"][0]["attempt_index"] = 2
    elif kind == "before_revision":
        broken["receipts"][0]["before"]["revision"] = 3
    elif kind == "command_branch":
        broken["commands"][0]["branch_id"] = "child"
    elif kind == "command_revision":
        broken["commands"][0]["expected_revision"] = 1
    elif kind == "duplicate_command":
        broken["commands"][1]["command_id"] = broken["commands"][0]["command_id"]
        broken["receipts"][1]["command_id"] = broken["commands"][0]["command_id"]
    elif kind == "budget":
        broken["budget"]["exact_queries"] += 1
    elif kind == "budget_event":
        broken["budget_events"][0]["count"] += 1
    elif kind == "budget_sequence":
        broken["budget_events"][0]["event_seq"] = 2
    elif kind == "snapshot":
        broken["snapshots"][0]["observation"]["state"]["registers"][0] = 8
        broken["snapshots"][0]["observation"]["state_id"] = state_id(broken["snapshots"][0]["observation"]["state"])
    elif kind == "snapshot_revision":
        broken["snapshots"][0]["observation"]["revision"] = 1
    elif kind == "snapshot_run":
        broken["snapshots"][0]["run_id"] = "foreign"
    elif kind in ("missing_snapshot_control", "missing_branch_control"):
        removed = "snapshot_created" if kind == "missing_snapshot_control" else "branch_created"
        broken["control_events"] = [e for e in broken["control_events"] if e["kind"] != removed]
        for index, event in enumerate(broken["control_events"], 1):
            event["event_seq"] = index
    elif kind == "branch_parent":
        broken["branches"][1]["parent_snapshot_id"] = "solved"
    elif kind == "branch_latest":
        broken["branches"][1]["latest"]["revision"] += 1
    elif kind == "branch_cycle":
        broken["snapshots"][0]["observation"]["branch_id"] = "child"
    elif kind == "branch_source_control":
        next(e for e in broken["control_events"] if e["kind"] == "branch_created")["payload"]["source_branch_id"] = "child"
    elif kind == "final_verification":
        broken["final_summary"]["final_verification"]["success"] = False
        broken["final_summary"]["status"] = "failed"
    elif kind == "final_branch":
        broken["final_summary"]["final_observation"] = broken["branches"][1]["latest"]
        broken["final_summary"]["final_verification"] = IndependentVerifier().check(TASK, broken["branches"][1]["latest"]["state"])
        broken["final_summary"]["status"] = "failed"
    elif kind == "final_metrics":
        broken["final_summary"]["metrics"]["exact_queries"] += 1
    else:
        broken["control_events"] = broken["control_events"][:-1]
    result = evaluator().replay(broken)
    assert result["valid"] is False
    assert result["violations"]


def test_unfinished_export_is_valid_without_success_claim(exported):
    exported["final_summary"] = None
    exported["control_events"] = exported["control_events"][:-1]
    assert evaluator().replay(exported)["valid"]


@pytest.mark.parametrize('field,value', [
    ('provider_calls', 999), ('input_tokens', 888), ('output_tokens', 777),
    ('provider_ms', 500.0), ('cost_amount', 77.0), ('cost_currency', 'USD'),
])
def test_replay_rejects_provider_metrics_without_usage_evidence(exported, field, value):
    exported['final_summary']['metrics'][field] = value
    if field == 'cost_amount':
        exported['final_summary']['metrics']['cost_currency'] = 'USD'
    assert not evaluator().replay(exported)['valid']


def test_replay_checks_exhausted_attempt_budget():
    store = SQLiteStore(":memory:")
    task = deepcopy(TASK)
    task["max_attempts"] = 1
    try:
        store.create_run("run-001", task, "main")
        store.execute(command(), RegisterRuntime())
        rejected = store.execute(command("over-budget", revision=1), RegisterRuntime())
        assert rejected["error"]["code"] == "budget_exhausted"
        assert evaluator().replay(store.export_run("run-001"))["valid"]
    finally:
        store.close()


def test_evaluate_continues_failed_summaries_and_isolates_config(exported):
    from world_model_lab.cli.assembly import assemble, make_config, task_digest
    store, evaluation, _ = assemble(":memory:", task_digest(TASK))
    try:
        configs = [make_config("real-1", deepcopy(TASK), "heuristic"), make_config("real-2", deepcopy(TASK), "exact_search")]
        original = deepcopy(configs)
        results = evaluation.evaluate(configs)
        assert len(results) == 2
        assert all(s["status"] == "success" for s in results)
        assert configs == original
        results[0]["final_observation"]["state"]["registers"][0] = -8
        assert store.observe("real-1", "main")["state"]["registers"] == [2, 1, 3, 4]
    finally:
        store.close()


def test_duplicate_run_ids_rejected_before_evaluation():
    with pytest.raises(PortError):
        evaluator().evaluate([config(), config()])


def test_fatal_storage_error_retains_completed_entries(exported):
    class ScriptedOrchestrator:
        def run(self, request):
            if request["run_id"] == "run-002":
                raise PortError("storage_error", "injected")
            value = deepcopy(exported["final_summary"])
            value["status"] = "failed"
            return value
    evaluation = evaluator({"heuristic": ScriptedOrchestrator()})
    with pytest.raises(PortError, match="injected"):
        evaluation.evaluate([config(), config("run-002"), config("run-003")])
    assert len(evaluation.completed_summaries) == 1


def test_reports_include_failures_unknown_usage_and_provenance(exported, tmp_path):
    success = deepcopy(exported["final_summary"])
    failure = deepcopy(success)
    failure.update(run_id="run-002", status="provider_error")
    failure["metrics"].update(provider_calls=1, input_tokens=None, output_tokens=None, cost_amount=None, wall_ms=30.0)
    paths = evaluator().write_report([success, failure], str(tmp_path))
    assert {Path(path).name for path in paths} == {"summary.json", "runs.jsonl", "report.md"}
    report = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert report["runs"] == 2
    assert report["successes"] == 1
    assert report["success_rate"] == 0.5
    assert report["input_tokens"]["total"] is None
    assert report["input_tokens"]["unknown_runs"] == 1
    assert len((tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "uncommitted" in text
    assert "provider_error" in text


def test_report_does_not_overwrite_existing_files(exported, tmp_path):
    (tmp_path / "report.md").write_text("preserved", encoding="utf-8")
    with pytest.raises(PortError):
        evaluator().write_report([exported["final_summary"]], str(tmp_path))
    assert (tmp_path / "report.md").read_text(encoding="utf-8") == "preserved"
