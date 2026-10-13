from copy import deepcopy
import json
from pathlib import Path

import pytest

from world_model_lab.contracts import PortError
from world_model_lab.verification.verifier import IndependentVerifier


GOLDEN = json.loads(Path("contracts/v1/golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", GOLDEN["verification_cases"])
def test_golden_goal_verification(case):
    result = IndependentVerifier().check(deepcopy(GOLDEN["task"]), {"env_version": "reg4/1.0.0", "registers": case["registers"]})
    assert result["success"] is case["success"]
    assert [item["code"] for item in result["violations"]] == case["violation_codes"]


@pytest.mark.parametrize("case", GOLDEN["transition_cases"])
def test_golden_transition_audits(case):
    error = None if case["error_code"] is None else {"code": case["error_code"], "message": "golden rejection"}
    result = {"before": {"env_version": "reg4/1.0.0", "registers": case["before"]}, "after": {"env_version": "reg4/1.0.0", "registers": case["after"]}, "accepted": case["accepted"], "error": error}
    assert IndependentVerifier().audit_transition(case["action"], case["allowed_ops"], result) == {"valid": True, "violations": []}


@pytest.mark.parametrize("action,after,accepted,error", [
    ({"op": "COPY", "source": 0, "target": 3}, [4, 2, 3, 4], True, None),
    ({"op": "ADD", "index": 0, "delta": 2}, [9, 2, 3, 4], True, None),
    ({"op": "SET", "index": 0, "value": 5}, [5, 0, 3, 4], True, None),
    ({"op": "SET", "index": 4, "value": 5}, [5, 2, 3, 4], False, {"code": "invalid_argument", "message": "bad"}),
    ({"op": "SET", "index": 4, "value": 5}, [1, 2, 3, 4], False, None),
])
def test_independent_audit_detects_injected_faults(action, after, accepted, error):
    before = [7, 2, 3, 4] if action["op"] == "ADD" else [1, 2, 3, 4]
    result = {"before": {"env_version": "reg4/1.0.0", "registers": before}, "after": {"env_version": "reg4/1.0.0", "registers": after}, "accepted": accepted, "error": error}
    assert IndependentVerifier().audit_transition(action, ["SET", "ADD", "COPY", "SWAP"], result)["valid"] is False


def test_violation_order_and_original_preserve_reference():
    task = deepcopy(GOLDEN["task"])
    result = IndependentVerifier().check(task, {"env_version": "reg4/1.0.0", "registers": [0, 0, 0, 0]})
    assert [(v["code"], v["index"]) for v in result["violations"]] == [("preserve_violation", 2), ("preserve_violation", 3), ("target_mismatch", 0), ("target_mismatch", 1)]
    result["violations"].clear()
    assert task == GOLDEN["task"]


def test_conflicting_goal_is_bad_input():
    task = deepcopy(GOLDEN["task"])
    task["goal"]["preserve"].append(0)
    with pytest.raises(PortError, match="conflicts"):
        IndependentVerifier().check(task, task["initial"])
