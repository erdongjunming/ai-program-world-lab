import ast
from copy import deepcopy
import importlib
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((ROOT / "docs/plan-v1/contracts/v1/golden.json").read_text(encoding="utf-8"))


def api():
    return importlib.import_module("world_model_lab.contracts")


def task():
    return deepcopy(GOLDEN["task"])


def candidate():
    return deepcopy(next(sample["value"] for sample in GOLDEN["schema_samples"] if sample["type"] == "Decision")["candidates"][0])


def decision():
    return {"schema_version": "1.0.0", "request_id": "request-001", "status": "candidates", "candidates": [candidate()], "error": None}


def observation():
    return deepcopy(next(sample["value"] for sample in GOLDEN["schema_samples"] if sample["type"] == "Observation"))


def summary():
    return {
        "schema_version": "1.0.0", "run_id": "run-001", "task_id": "swap-demo-001", "status": "failed",
        "final_observation": observation(),
        "final_verification": {"schema_version": "1.0.0", "task_id": "swap-demo-001", "state_id": observation()["state_id"], "success": False, "violations": [{"code": "target_mismatch", "index": 0, "expected": 2, "actual": 1}]},
        "metrics": {"action_attempts": 0, "applied_actions": 0, "invalid_actions": 0, "decision_calls": 0, "proposal_count": 0, "exact_queries": 0, "model_queries": 0, "cache_hits": 0, "provider_calls": 0, "input_tokens": None, "output_tokens": None, "wall_ms": 0.0, "provider_ms": 0.0, "cost_amount": None, "cost_currency": None},
        "provenance": {"git_commit": "uncommitted", "contract_digest": observation()["state_id"], "task_set_digest": observation()["state_id"], "env_version": "reg4/1.0.0", "seed": 42, "provider": None, "model": None, "config_digest": observation()["state_id"]},
    }


def receipt():
    before = observation()
    after = deepcopy(before)
    after["revision"] = 1
    return {"schema_version": "1.0.0", "run_id": "run-001", "command_id": "cmd-001", "disposition": "invalid", "attempt_index": 1, "before": before, "after": after, "error": {"code": "malformed_action", "message": "bad action"}}


def exported():
    return {"schema_version": "1.0.0", "run_id": "run-001", "task": task(), "initial_branch_id": "main-001", "branches": [{"branch_id": "main-001", "parent_snapshot_id": None, "latest": observation()}], "snapshots": [], "commands": [], "receipts": [], "budget": {"action_attempts": 0, "decision_calls": 0, "proposal_count": 0, "exact_queries": 0, "model_queries": 0}, "budget_events": [], "control_events": [], "final_summary": None}


@pytest.mark.parametrize("sample", GOLDEN["schema_samples"])
def test_frozen_schema_samples(sample):
    api().validate_object(sample["type"], sample["value"])


@pytest.mark.parametrize("type_name,factory", [("Task", task), ("Observation", observation), ("StepReceipt", receipt), ("RunSummary", summary), ("RunExport", exported)])
def test_complete_public_samples_and_unknown_fields(type_name, factory):
    value = factory()
    api().validate_object(type_name, value)
    value["unknown"] = 1
    with pytest.raises(api().PortError, match="unknown|Additional") as exc:
        api().validate_object(type_name, value)
    assert exc.value.code == "schema_mismatch"


def test_decision_request_complete_sample():
    request = {"schema_version": "1.0.0", "request_id": "req-1", "task": task(), "observation": observation(), "budget": {"attempts": 20, "decisions": 20, "proposals": 40, "plan_evaluations": 5000}, "history": [receipt()]}
    api().validate_object("DecisionRequest", request)
    request["budget"]["attempts"] = True
    with pytest.raises(api().PortError):
        api().validate_object("DecisionRequest", request)


@pytest.mark.parametrize("value", [True, False, 1.0, -1.0])
def test_registers_reject_non_integer_values(value):
    state = observation()["state"]
    state["registers"][0] = value
    with pytest.raises(api().PortError):
        api().state_id(state)


@pytest.mark.parametrize("case", GOLDEN["hash_cases"])
def test_canonical_frozen_state_hash(case):
    assert api().state_id(case["state"]) == case["state_id"]
    reversed_state = {"registers": case["state"]["registers"], "env_version": "reg4/1.0.0"}
    assert api().state_id(reversed_state) == case["state_id"]


def test_canonical_unicode_and_state_extra_fields():
    assert api().canonical_json({"z": "\u4e2d", "a": [1, None]}) == '{"a":[1,null],"z":"\u4e2d"}'
    state = observation()["state"]
    state["extra"] = 1
    with pytest.raises(api().PortError):
        api().state_id(state)


@pytest.mark.parametrize("bad", ['{"x":1,"x":2}', '[NaN]', '[Infinity]', '[-Infinity]', '1e999', '{', '"\\ud800"'])
def test_json_parser_rejects_unsafe_or_malformed_json(bad):
    with pytest.raises(api().PortError) as exc:
        api().parse_json(bad)
    assert exc.value.code == "schema_mismatch"


def test_json_size_and_depth_boundaries():
    assert api().parse_json('"' + "x" * (1024 * 1024 - 2) + '"') == "x" * (1024 * 1024 - 2)
    with pytest.raises(api().PortError):
        api().parse_json('"' + "x" * (1024 * 1024 - 1) + '"')
    assert api().parse_json("[" * 32 + "0" + "]" * 32)
    with pytest.raises(api().PortError):
        api().parse_json("[" * 33 + "0" + "]" * 33)
    with pytest.raises(api().PortError):
        api().canonical_json(float("nan"))
    cyclic = []
    cyclic.append(cyclic)
    with pytest.raises(api().PortError):
        api().canonical_json(cyclic)


@pytest.mark.parametrize("change", ["duplicate_targets", "empty_goal", "conflicting_preserve", "duplicate_ops", "empty_ops", "bad_version"])
def test_task_cross_field_constraints(change):
    value = task()
    if change == "duplicate_targets":
        value["goal"]["targets"].append({"index": 0, "value": 3})
    elif change == "empty_goal":
        value["goal"] = {"targets": [], "preserve": []}
    elif change == "conflicting_preserve":
        value["goal"]["preserve"].append(0)
    elif change == "duplicate_ops":
        value["allowed_ops"].append("SWAP")
    elif change == "empty_ops":
        value["allowed_ops"] = []
    else:
        value["schema_version"] = "1.1.0"
    with pytest.raises(api().PortError):
        api().validate_task(value)


def test_preserve_target_overlap_equal_to_initial_is_valid():
    value = task()
    value["goal"] = {"targets": [{"index": 0, "value": 1}], "preserve": [0]}
    api().validate_task(value)


@pytest.mark.parametrize("change", ["stop_with_candidates", "error_without_error", "empty_candidates", "candidate_with_error", "none_with_predictions", "wrong_prediction_count", "bool_confidence", "nan_confidence"])
def test_decision_cross_field_constraints(change):
    value = decision()
    if change == "stop_with_candidates":
        value["status"] = "stop"
    elif change == "error_without_error":
        value["status"] = "error"
        value["candidates"] = []
    elif change == "empty_candidates":
        value["candidates"] = []
    elif change == "candidate_with_error":
        value["error"] = {"code": "provider_protocol", "message": "bad"}
    elif change == "none_with_predictions":
        value["candidates"][0]["predicted_states"] = [observation()["state"]]
    elif change == "wrong_prediction_count":
        value["candidates"][0]["prediction_kind"] = "exact"
        value["candidates"][0]["predicted_states"] = [observation()["state"], observation()["state"]]
    elif change == "bool_confidence":
        value["candidates"][0]["confidence"] = True
    else:
        value["candidates"][0]["confidence"] = float("nan")
    with pytest.raises(api().PortError):
        api().validate_decision(value)


@pytest.mark.parametrize("status", ["stop", "error"])
def test_valid_non_candidate_decisions(status):
    value = decision()
    value.update(status=status, candidates=[], error=None if status == "stop" else {"code": "provider_timeout", "message": "timeout"})
    api().validate_decision(value)


def test_prediction_status_constraints():
    value = deepcopy(next(sample["value"] for sample in GOLDEN["schema_samples"] if sample["type"] == "Prediction"))
    api().validate_prediction(value)
    value["status"] = "abstain"
    with pytest.raises(api().PortError):
        api().validate_prediction(value)
    value["next_state"] = None
    value["error"] = {"code": "prediction_unavailable", "message": "unknown"}
    api().validate_prediction(value)
    value["status"] = "predicted"
    with pytest.raises(api().PortError):
        api().validate_prediction(value)


def test_observation_hash_and_receipt_consistency():
    value = observation()
    value["state"]["registers"][0] = 8
    with pytest.raises(api().PortError):
        api().validate_object("Observation", value)
    value = receipt()
    value["after"]["revision"] = 0
    with pytest.raises(api().PortError):
        api().validate_object("StepReceipt", value)


def test_summary_state_and_verification_must_agree():
    value = summary()
    value["final_verification"]["state_id"] = "sha256:" + "0" * 64
    with pytest.raises(api().PortError):
        api().validate_object("RunSummary", value)


def test_audit_failure_may_have_a_valid_final_goal_state():
    value = summary()
    value["status"] = "audit_failed"
    value["final_verification"].update(success=True, violations=[])
    api().validate_object("RunSummary", value)


def test_success_summary_requires_successful_verification():
    value = summary()
    value["status"] = "success"
    with pytest.raises(api().PortError):
        api().validate_object("RunSummary", value)


@pytest.mark.parametrize("type_name", ["Metrics", "ProviderUsage"])
def test_zero_offline_cost_does_not_require_currency(type_name):
    value = summary()["metrics"] if type_name == "Metrics" else {"provider_calls": 0, "input_tokens": None, "output_tokens": None, "provider_ms": 0.0, "cost_amount": 0.0, "cost_currency": None}
    value["cost_amount"] = 0.0
    api().validate_object(type_name, value)
    value["cost_amount"] = 1.0
    with pytest.raises(api().PortError):
        api().validate_object(type_name, value)


def test_port_error_preserves_machine_readable_code():
    error = api().PortError("schema_mismatch", "invalid object")
    assert error.code == "schema_mismatch"
    assert error.message == "invalid object"
    assert str(error) == "invalid object"


def test_frozen_files_unchanged_and_runtime_types_match():
    frozen = ROOT / "docs/plan-v1/contracts/v1"
    deployed = ROOT / "contracts/v1"
    for name in ["types.pyi", "ports.pyi", "schema.json", "golden.json"]:
        assert (deployed / name).read_bytes() == (frozen / name).read_bytes()
    expected = ast.parse((frozen / "types.pyi").read_text(encoding="utf-8"))
    actual = ast.parse((ROOT / "src/world_model_lab/contracts/types.py").read_text(encoding="utf-8"))
    assert ast.dump(actual) == ast.dump(expected)
    for node in expected.body:
        if isinstance(node, ast.ClassDef):
            assert hasattr(api(), node.name)


def test_compatibility_and_contract_digest():
    api().check_compatibility("1.0.0", "reg4/1.0.0")
    with pytest.raises(api().PortError):
        api().check_compatibility("1.0.1", "reg4/1.0.0")
    digest = api().contract_digest()
    import hashlib
    files = ROOT / "contracts/v1"
    payload = "".join(f"contracts/v1/{name}:{hashlib.sha256((files / name).read_bytes()).hexdigest()}\n" for name in sorted(["schema.json", "types.pyi", "ports.pyi", "golden.json"]))
    assert digest == "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
    assert digest == 'sha256:5d64f2f0b576b5f1d841bdc817c0c8097982a3aa7cd570e5ffd30cf989a98aa5'


@pytest.mark.parametrize("type_name,bad", [("Id", "abc\n"), ("Digest", "sha256:" + "0" * 64 + "\n")])
def test_identifiers_reject_trailing_newline(type_name, bad):
    with pytest.raises(api().PortError):
        api().validate_object(type_name, bad)


def test_protocol_signatures_match_frozen_stubs():
    expected = ast.parse((ROOT / "contracts/v1/ports.pyi").read_text(encoding="utf-8"))
    actual = ast.parse((ROOT / "src/world_model_lab/contracts/ports.py").read_text(encoding="utf-8"))
    def signatures(module):
        return {node.name: {method.name: (ast.dump(method.args), ast.dump(method.returns)) for method in node.body if isinstance(method, ast.FunctionDef)} for node in module.body if isinstance(node, ast.ClassDef)}
    assert signatures(expected) == signatures(actual)


def test_frozen_typeddict_fields_and_literals_match_schema():
    import typing
    schema = json.loads((ROOT / "contracts/v1/schema.json").read_text(encoding="utf-8"))
    types = importlib.import_module("world_model_lab.contracts.types")
    for name, public_type in vars(types).items():
        if typing.is_typeddict(public_type):
            if name.endswith("Action"):
                operation = name[:-6].upper()
                definition = next(branch for branch in schema["$defs"]["Action"]["oneOf"] if branch["properties"]["op"]["const"] == operation)
            else:
                definition = schema["$defs"][name]
            assert set(typing.get_type_hints(public_type)) == set(definition["properties"]) == set(definition["required"])
    assert set(typing.get_args(types.Operation)) == set(schema["$defs"]["Operation"]["enum"])
    assert set(typing.get_args(types.ErrorCode)) == set(schema["$defs"]["ErrorCode"]["enum"])


def test_packaged_schema_compatibility_and_digest_match_frozen_files():
    package = ROOT / "src/world_model_lab/contracts"
    for name in ["schema.json", "compatibility.json", "digest.json"]:
        assert (package / name).read_bytes() == (ROOT / "contracts/v1" / name).read_bytes()
    import hashlib
    metadata = json.loads((package / "digest.json").read_text(encoding="utf-8"))
    assert metadata["behavior_sha256"] == hashlib.sha256((ROOT / metadata["behavior_file"]).read_bytes()).hexdigest()


def test_runtime_satisfies_protocol_assignment():
    from world_model_lab.contracts import RuntimePort
    from world_model_lab.env import RegisterRuntime
    port: RuntimePort = RegisterRuntime()
    assert port.transition(observation()["state"], {"op": "SET", "index": 0, "value": 1}, ["SET"])["accepted"]
