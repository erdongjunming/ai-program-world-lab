from copy import deepcopy
from typing import Literal, cast

from world_model_lab.contracts import (
    AuditResult, BudgetUsage, Observation, PortError, ProviderUsage, RunExport, RuntimePort,
    State, TransitionResult, VerifierPort, state_id, validate_object,
)


_BudgetField = Literal["action_attempts", "decision_calls", "proposal_count", "exact_queries", "model_queries"]
_BUDGET_FIELDS: tuple[_BudgetField, ...] = ("action_attempts", "decision_calls", "proposal_count", "exact_queries", "model_queries")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PortError("audit_failed", message)


def _observation(branch: str, revision: int, state: State) -> Observation:
    return {"branch_id": branch, "revision": revision, "state_id": state_id(state), "state": deepcopy(state)}


def _reconstruct(exported: RunExport, runtime: RuntimePort, verifier: VerifierPort) -> None:
    run_id, task = exported["run_id"], exported["task"]
    branches = {record["branch_id"]: record for record in exported["branches"]}
    snapshots = {snapshot["snapshot_id"]: snapshot for snapshot in exported["snapshots"]}
    initial = exported["initial_branch_id"]
    _require(len(branches) == len(exported["branches"]) <= 16, "Duplicate or excessive branch records")
    _require(len(snapshots) == len(exported["snapshots"]) <= 64, "Duplicate or excessive snapshot records")
    _require(initial in branches and branches[initial]["parent_snapshot_id"] is None, "Missing initial branch or invalid initial ancestry")
    _require(bool(exported["branches"]) and exported["branches"][0]["branch_id"] == initial, "Initial branch must be first in branch creation order")

    current: dict[str, Observation] = {}
    visiting: set[str] = set()

    def birth(branch: str) -> Observation:
        if branch in current:
            return current[branch]
        _require(branch in branches and branch not in visiting, "Missing or cyclic branch ancestry")
        visiting.add(branch)
        parent_id = branches[branch]["parent_snapshot_id"]
        if branch == initial:
            observation = _observation(branch, 0, task["initial"])
        else:
            _require(parent_id is not None and parent_id in snapshots, "Child branch has no valid source snapshot")
            assert parent_id is not None
            snapshot = snapshots[parent_id]
            source = snapshot["observation"]["branch_id"]
            birth(source)
            observation = _observation(branch, 0, snapshot["observation"]["state"])
        visiting.remove(branch)
        current[branch] = observation
        return observation

    for branch in branches:
        birth(branch)
    history = {(branch, 0): deepcopy(observation) for branch, observation in current.items()}
    revision_positions = {(branch, 0): 0 for branch in branches}
    first_positions: dict[str, int] = {}
    attempts = 0
    seen_commands: set[str] = set()
    _require(len(exported["commands"]) == len(exported["receipts"]), "Command/Receipt count mismatch")
    for position, (command, receipt) in enumerate(zip(exported["commands"], exported["receipts"]), 1):
        key, branch = command["command_id"], command["branch_id"]
        _require(key not in seen_commands, "Duplicate command_id in persisted command sequence")
        seen_commands.add(key)
        _require(command["run_id"] == receipt["run_id"] == run_id and receipt["command_id"] == key, "Command/Receipt run or command identity mismatch")
        _require(branch in current and receipt["before"]["branch_id"] == receipt["after"]["branch_id"] == branch, "Command/Receipt branch identity mismatch")
        before = current[branch]
        _require(receipt["before"] == before, "Receipt before does not match reconstructed branch revision")
        first_positions.setdefault(branch, position)
        if command["expected_revision"] != before["revision"]:
            expected_rejection = "state_conflict"
        elif attempts >= task["max_attempts"]:
            expected_rejection = "budget_exhausted"
        else:
            expected_rejection = None
        if expected_rejection is not None:
            _require(receipt["disposition"] == "rejected" and receipt["attempt_index"] is None and receipt["after"] == before, "Rejected command advanced State, revision or attempts")
            _require(receipt["error"] is not None and receipt["error"]["code"] == expected_rejection, "Rejected command error priority mismatch")
            continue
        _require(receipt["disposition"] != "rejected", "Command was rejected despite available budget and matching revision")
        attempts += 1
        _require(receipt["attempt_index"] == attempts, "Global attempt_index sequence is not continuous")
        recorded: TransitionResult = {"before": deepcopy(before["state"]), "after": deepcopy(receipt["after"]["state"]), "accepted": receipt["disposition"] == "applied", "error": deepcopy(receipt["error"])}
        audit = verifier.audit_transition(deepcopy(command["action"]), deepcopy(task["allowed_ops"]), recorded)
        _require(audit["valid"], "Independent transition audit failed: " + ", ".join(audit["violations"]))
        expected = runtime.transition(deepcopy(before["state"]), deepcopy(command["action"]), deepcopy(task["allowed_ops"]))
        validate_object("TransitionResult", expected)
        expected_code = None if expected["error"] is None else expected["error"]["code"]
        actual_code = None if receipt["error"] is None else receipt["error"]["code"]
        _require(recorded["accepted"] == expected["accepted"] and actual_code == expected_code, "Receipt disposition/error differs from Runtime replay")
        after = _observation(branch, before["revision"] + 1, expected["after"])
        _require(receipt["after"] == after, "Receipt after differs from Runtime replay")
        current[branch] = after
        history[(branch, after["revision"])] = deepcopy(after)
        revision_positions[(branch, after["revision"])] = position

    for branch, record in branches.items():
        _require(record["latest"] == current[branch], "Branch latest differs from reconstructed final revision")
    for snapshot in snapshots.values():
        observation = snapshot["observation"]
        observation_key = (observation["branch_id"], observation["revision"])
        _require(snapshot["run_id"] == run_id and observation_key in history and history[observation_key] == observation, "Snapshot is not an exact historical branch Observation")

    def birth_position(branch: str) -> int:
        parent = branches[branch]["parent_snapshot_id"]
        if parent is None:
            return 0
        source = snapshots[parent]["observation"]
        return max(birth_position(source["branch_id"]), revision_positions[(source["branch_id"], source["revision"])])

    for branch, position in first_positions.items():
        _require(position > birth_position(branch), "Child command precedes the source snapshot revision")

    sums: BudgetUsage = {"action_attempts": 0, "decision_calls": 0, "proposal_count": 0, "exact_queries": 0, "model_queries": 0}
    action_events = 0
    for sequence, event in enumerate(exported["budget_events"], 1):
        _require(event["event_seq"] == sequence, "Budget event sequence is not continuous")
        sums[event["kind"]] += event["count"]
        if event["kind"] == "action_attempts":
            _require(event["count"] == 1, "Each action budget reservation must consume exactly one attempt")
            action_events += 1
    _require(sums == exported["budget"] and sums["action_attempts"] == action_events == attempts, "Budget events, usage and action facts disagree")
    _require(sums["action_attempts"] <= task["max_attempts"] and sums["decision_calls"] <= task["max_decisions"] and sums["proposal_count"] <= task["max_proposals"] and sums["exact_queries"] + sums["model_queries"] <= task["max_plan_evaluations"], "Persisted budgets exceed Task limits")

    known_branches = {initial}
    known_snapshots: set[str] = set()
    active_branch = initial
    terminal_events = 0
    created_branches: list[str] = [initial]
    created_snapshots: list[str] = []
    provider_usages: list[ProviderUsage] = []
    missing_usage = 0
    for sequence, control in enumerate(exported["control_events"], 1):
        _require(control["event_seq"] == sequence, "Control event sequence is not continuous")
        _require(terminal_events == 0, "Control event occurred after run termination")
        payload, kind = control["payload"], control["kind"]
        if kind == "snapshot_created":
            snapshot_id = payload.get("snapshot_id")
            _require(isinstance(snapshot_id, str) and snapshot_id in snapshots and snapshot_id not in known_snapshots, "Snapshot control identity mismatch")
            snapshot_id = cast(str, snapshot_id)
            source_branch = snapshots[snapshot_id]["observation"]["branch_id"]
            _require(source_branch in known_branches and payload.get("branch_id") == source_branch, "Snapshot created before its branch or with wrong source branch")
            known_snapshots.add(snapshot_id)
            created_snapshots.append(snapshot_id)
        elif kind == "branch_created":
            branch_id, snapshot_id = payload.get("branch_id"), payload.get("snapshot_id")
            _require(isinstance(branch_id, str) and branch_id in branches and branch_id not in known_branches, "Branch control identity mismatch")
            _require(isinstance(snapshot_id, str) and snapshot_id in known_snapshots, "Branch was created before its source snapshot")
            branch_id, snapshot_id = cast(str, branch_id), cast(str, snapshot_id)
            _require(branches[branch_id]["parent_snapshot_id"] == snapshot_id and payload.get("source_branch_id") == snapshots[snapshot_id]["observation"]["branch_id"], "Branch control and recorded ancestry disagree")
            known_branches.add(branch_id)
            created_branches.append(branch_id)
        elif kind == "branch_selected":
            selected = payload.get("branch_id")
            _require(isinstance(selected, str) and selected in known_branches, "Selected branch was not created in this run")
            active_branch = cast(str, selected)
        elif kind == "decision_recorded" and "decision" in payload:
            validate_object("Decision", payload["decision"])
            decision = cast(dict[str, object], payload["decision"])
            _require(payload.get("request_id") == decision["request_id"], "Decision control request identity mismatch")
        elif kind == "provider_usage":
            _require("usage" in payload, "Provider usage control is missing usage evidence")
            if payload["usage"] is None:
                missing_usage += 1
            else:
                validate_object("ProviderUsage", payload["usage"])
                provider_usages.append(cast(ProviderUsage, payload["usage"]))
        elif kind in ("run_finished", "run_cancelled"):
            summary = exported["final_summary"]
            _require(summary is not None, "Termination event has no final summary")
            assert summary is not None
            _require(payload.get("status") == summary["status"] and (kind == "run_cancelled") == (summary["status"] == "cancelled"), "Termination event and final summary status disagree")
            terminal_events += 1
    _require(created_branches == [record["branch_id"] for record in exported["branches"]], "Branch creation events do not match exported creation order")
    _require(created_snapshots == [snapshot["snapshot_id"] for snapshot in exported["snapshots"]], "Snapshot creation events do not match exported creation order")
    summary = exported["final_summary"]
    _require(terminal_events == (0 if summary is None else 1), "Final summary/termination event count mismatch")
    if summary is not None:
        _require(summary["run_id"] == run_id and summary["task_id"] == task["task_id"], "Final summary run/task identity mismatch")
        _require(summary["final_observation"] == current[active_branch], "Final summary does not identify actual active branch terminal State")
        verified = verifier.check(deepcopy(task), deepcopy(current[active_branch]["state"]))
        _require(summary["final_verification"] == verified, "Final verification differs from independent goal check")
        for field in _BUDGET_FIELDS:
            _require(summary["metrics"][field] == sums[field], "Final metric budget differs from persisted budget events")
        _require(summary["metrics"]["applied_actions"] == sum(receipt["disposition"] == "applied" for receipt in exported["receipts"]) and summary["metrics"]["invalid_actions"] == sum(receipt["disposition"] == "invalid" for receipt in exported["receipts"]), "Final applied/invalid metrics differ from receipts")
        metrics = summary["metrics"]
        _require(metrics["provider_calls"] == sum(u["provider_calls"] for u in provider_usages) + missing_usage,
                 "Provider call total differs from usage evidence")
        _require(metrics["provider_ms"] == sum(u["provider_ms"] for u in provider_usages),
                 "Provider duration differs from usage evidence")
        currencies = {u["cost_currency"] for u in provider_usages if u["cost_currency"] is not None}
        _require(metrics["cost_currency"] == (next(iter(currencies), None) if len(currencies) <= 1 else None),
                 "Provider cost currency differs from usage evidence")
        for usage_field in ("input_tokens", "output_tokens", "cost_amount"):
            values = [u[usage_field] for u in provider_usages]
            expected_total = None if missing_usage or any(v is None for v in values) or (
                usage_field == "cost_amount" and len(currencies) > 1) else sum(cast(list[int | float], values))
            _require(metrics[usage_field] == expected_total, "Provider total differs from usage evidence: " + usage_field)
        _require(summary["provenance"]["seed"] == task["seed"] and summary["provenance"]["env_version"] == task["initial"]["env_version"], "Final provenance and Task disagree")


def replay(exported: RunExport, runtime: RuntimePort, verifier: VerifierPort) -> AuditResult:
    try:
        validate_object("RunExport", exported)
        _reconstruct(deepcopy(exported), runtime, verifier)
    except PortError as error:
        return {"valid": False, "violations": [f"{error.code}: {error.message}"]}
    return {"valid": True, "violations": []}
