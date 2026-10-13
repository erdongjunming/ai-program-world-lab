from copy import deepcopy
import importlib
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((ROOT / "docs/plan-v1/contracts/v1/golden.json").read_text(encoding="utf-8"))


def runtime():
    return importlib.import_module("world_model_lab.env").RegisterRuntime()


def state(registers=None):
    return {"env_version": "reg4/1.0.0", "registers": [1, 2, 3, 4] if registers is None else registers}


@pytest.mark.parametrize("case", GOLDEN["transition_cases"], ids=lambda case: case["case_id"])
def test_frozen_transitions(case):
    before = state(case["before"][:])
    original = deepcopy(before)
    result = runtime().transition(before, case["action"], case["allowed_ops"])
    assert result["before"] == original
    assert result["after"] == state(case["after"])
    assert result["accepted"] is case["accepted"]
    assert (None if result["error"] is None else result["error"]["code"]) == case["error_code"]
    assert before == original


@pytest.mark.parametrize("action", [None, [], "SET", 1, {}, {"op": "SET", "index": -1, "value": False}, {"op": "SET", "index": 0.0, "value": 2}, {"op": "COPY", "source": 0, "target": 1, "extra": 1}])
def test_malformed_actions_precede_argument_and_allowlist_errors(action):
    result = runtime().transition(state(), action, ["ADD"])
    assert result["error"]["code"] == "malformed_action"
    assert result["after"] == state()


@pytest.mark.parametrize("action", [{"op": "SET", "index": -1, "value": 0}, {"op": "COPY", "source": 0, "target": 4}, {"op": "SWAP", "left": -1, "right": 0}, {"op": "ADD", "index": 0, "delta": -3}])
def test_out_of_range_precedes_forbidden(action):
    result = runtime().transition(state(), action, ["SET"])
    assert result["error"]["code"] == "invalid_argument"


@pytest.mark.parametrize("bad_state", [state([1, 2, 3]), state([True, 2, 3, 4]), {"env_version": "other", "registers": [1, 2, 3, 4]}, {"env_version": "reg4/1.0.0", "registers": [1, 2, 3, 4], "extra": 1}])
def test_invalid_state_is_port_error(bad_state):
    contracts = importlib.import_module("world_model_lab.contracts")
    with pytest.raises(contracts.PortError) as exc:
        runtime().transition(bad_state, {}, ["SET"])
    assert exc.value.code == "schema_mismatch"


@pytest.mark.parametrize("allowed_ops", [[], ["SET", "SET"], ["RUN"], "SET", [True]])
def test_invalid_allowed_ops_is_port_error(allowed_ops):
    contracts = importlib.import_module("world_model_lab.contracts")
    with pytest.raises(contracts.PortError) as exc:
        runtime().transition(state(), {}, allowed_ops)
    assert exc.value.code == "schema_mismatch"


@pytest.mark.parametrize("action", [{"op": "COPY", "source": 0, "target": 3}, {"op": "SET", "index": 4, "value": 1}])
def test_all_states_are_independent_mutable_values(action):
    initial = state()
    result = runtime().transition(initial, action, ["SET", "COPY"])
    result["after"]["registers"][0] = 8
    assert result["before"] == state()
    assert initial == state()
    result["before"]["registers"][1] = -8
    assert initial == state()


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize("value", [-8, 8])
def test_set_only_changes_requested_index(index, value):
    expected = [1, 2, 3, 4]
    expected[index] = value
    result = runtime().transition(state(), {"op": "SET", "index": index, "value": value}, ["SET"])
    assert result["after"] == state(expected)


@pytest.mark.parametrize("left", range(4))
@pytest.mark.parametrize("right", range(4))
def test_swap_twice_restores_original(left, right):
    action = {"op": "SWAP", "left": left, "right": right}
    first = runtime().transition(state(), action, ["SWAP"])
    second = runtime().transition(first["after"], action, ["SWAP"])
    assert second["after"] == state()


@pytest.mark.parametrize("source", range(4))
@pytest.mark.parametrize("target", range(4))
def test_copy_direction_and_source_preservation(source, target):
    expected = [1, 2, 3, 4]
    expected[target] = expected[source]
    result = runtime().transition(state(), {"op": "COPY", "source": source, "target": target}, ["COPY"])
    assert result["after"] == state(expected)
    assert result["after"]["registers"][source] == source + 1


@pytest.mark.parametrize("value", range(-8, 9))
@pytest.mark.parametrize("delta", range(-2, 3))
def test_add_clips_all_integer_boundaries(value, delta):
    result = runtime().transition(state([value, 2, 3, 4]), {"op": "ADD", "index": 0, "delta": delta}, ["ADD"])
    expected = value + delta
    if expected > 8:
        expected = 8
    elif expected < -8:
        expected = -8
    assert result["after"] == state([expected, 2, 3, 4])


def test_determinism_over_repeated_calls():
    action = {"op": "SWAP", "left": 0, "right": 3}
    expected = {"before": state(), "after": state([4, 2, 3, 1]), "accepted": True, "error": None}
    assert all(runtime().transition(state(), action, ["SWAP"]) == expected for _ in range(100))
