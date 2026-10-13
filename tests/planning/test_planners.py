from copy import deepcopy
from collections import Counter

import pytest

from world_model_lab.contracts import PortError, state_id, validate_decision
from world_model_lab.env import RegisterRuntime
from world_model_lab.planning import ExactSearchPlanner, HeuristicPlanner, OfflineDecisionFactory, RandomPlanner
from world_model_lab.planning.random_policy import enumerate_actions
from world_model_lab.verification import IndependentVerifier


def request(ops=None, value=5, attempts=20, queries=5000):
    task = {"schema_version": "1.0.0", "task_id": "restricted-test", "family": "restricted", "initial": {"env_version": "reg4/1.0.0", "registers": [0, 0, 0, 0]}, "goal": {"targets": [{"index": 0, "value": value}], "preserve": [1, 2, 3]}, "allowed_ops": ops or ["ADD"], "max_attempts": 20, "max_decisions": 20, "max_proposals": 40, "max_plan_evaluations": 5000, "seed": 42}
    state = deepcopy(task["initial"])
    return {"schema_version": "1.0.0", "request_id": "request-test", "task": task, "observation": {"branch_id": "main", "revision": 0, "state_id": state_id(state), "state": state}, "budget": {"attempts": attempts, "decisions": 20, "proposals": 40, "plan_evaluations": queries}, "history": []}


class MeteredRuntime:
    def __init__(self, limit):
        self.limit = limit
        self.queries = 0

    def transition(self, state, action, allowed_ops):
        if self.queries >= self.limit:
            raise PortError("budget_exhausted", "test planning budget exhausted")
        self.queries += 1
        return RegisterRuntime().transition(state, action, allowed_ops)


def test_action_space_has_frozen_counts_and_order():
    actions = enumerate_actions(["SWAP", "COPY", "ADD", "SET"])
    assert Counter(a["op"] for a in actions) == {"SET": 68, "ADD": 20, "COPY": 16, "SWAP": 16}
    assert actions[0] == {"op": "SET", "index": 0, "value": -8}
    assert actions[68] == {"op": "ADD", "index": 0, "delta": -2}
    assert actions[-1] == {"op": "SWAP", "left": 3, "right": 3}


def test_restricted_add_exact_search_is_three_steps_and_uses_metered_runtime():
    runtime = MeteredRuntime(5000)
    req = request()
    decision = ExactSearchPlanner(runtime, IndependentVerifier()).decide(req)
    validate_decision(decision)
    candidate = decision["candidates"][0]
    assert len(candidate["actions"]) == 3
    assert all(a["op"] == "ADD" for a in candidate["actions"])
    assert candidate["prediction_kind"] == "exact"
    assert candidate["predicted_states"][-1]["registers"] == [5, 0, 0, 0]
    assert 0 < runtime.queries <= 5000
    assert req["observation"]["state"]["registers"] == [0, 0, 0, 0]


@pytest.mark.parametrize("request_limit,wrapper_limit", [(1, 5000), (5000, 1)])
def test_exact_search_returns_structured_budget_exhaustion(request_limit, wrapper_limit):
    runtime = MeteredRuntime(wrapper_limit)
    decision = ExactSearchPlanner(runtime, IndependentVerifier()).decide(request(queries=request_limit))
    assert decision["status"] == "error"
    assert decision["error"]["code"] == "budget_exhausted"
    assert runtime.queries == 1
    validate_decision(decision)


def test_exact_search_stops_when_restricted_state_space_cannot_reach_goal():
    runtime = MeteredRuntime(100)
    assert ExactSearchPlanner(runtime, IndependentVerifier()).decide(request(["COPY"], 1))["status"] == "stop"
    assert runtime.queries == 16


@pytest.mark.parametrize("planner", [RandomPlanner(), HeuristicPlanner(IndependentVerifier()), ExactSearchPlanner(MeteredRuntime(0), IndependentVerifier())])
def test_satisfied_goal_stops_without_actions(planner):
    result = planner.decide(request(value=0, queries=0))
    assert result["status"] == "stop"
    assert result["candidates"] == []
    assert planner.usage("request-test") is None


def test_heuristic_set_and_clipped_add():
    verifier = IndependentVerifier()
    assert HeuristicPlanner(verifier).decide(request(["SET", "ADD"]))["candidates"][0]["actions"] == [{"op": "SET", "index": 0, "value": 5}]
    assert HeuristicPlanner(verifier).decide(request())["candidates"][0]["actions"] == [{"op": "ADD", "index": 0, "delta": 2}]
    assert HeuristicPlanner(verifier).decide(request(["COPY"]))["status"] == "stop"


def test_random_is_repeatable_and_factory_never_shares_planner():
    req = request(["SET", "ADD", "COPY", "SWAP"])
    first = RandomPlanner().decide(req)
    assert first == RandomPlanner().decide(deepcopy(req))
    factory = OfflineDecisionFactory(IndependentVerifier())
    config = {"run_id": "run-test", "task": req["task"], "planner_name": "random", "run_timeout_ms": 1000, "provider_timeout_ms": 1000, "max_provider_calls": 0, "max_api_cost": None, "cost_currency": None}
    assert factory.build(config, MeteredRuntime(0), None) is not factory.build(config, MeteredRuntime(0), None)
    config["planner_name"] = "remote-provider"
    with pytest.raises(PortError):
        factory.build(config, MeteredRuntime(0), None)
