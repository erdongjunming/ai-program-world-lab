from collections import deque
from copy import deepcopy
from typing import TypeAlias

from world_model_lab.contracts import (
    Action, Decision, DecisionRequest, PortError, ProviderUsage, RuntimePort,
    State, VerifierPort, validate_object,
)
from .random_policy import enumerate_actions, failure, proposed, stop


StateKey: TypeAlias = tuple[str, int, int, int, int]


def _key(state: State) -> StateKey:
    registers = state["registers"]
    return state["env_version"], registers[0], registers[1], registers[2], registers[3]


class ExactSearchPlanner:
    def __init__(self, runtime: RuntimePort, verifier: VerifierPort) -> None:
        self._runtime = runtime
        self._verifier = verifier

    def decide(self, request: DecisionRequest) -> Decision:
        validate_object("DecisionRequest", request)
        task, initial = request["task"], deepcopy(request["observation"]["state"])
        if self._verifier.check(task, initial)["success"]:
            return stop(request)
        if request["budget"]["attempts"] == 0 or request["budget"]["proposals"] == 0:
            return failure(request, "budget_exhausted", "No action or proposal budget remains")
        actions = enumerate_actions(task["allowed_ops"])
        initial_key = _key(initial)
        states = {initial_key: initial}
        parents: dict[StateKey, tuple[StateKey, Action]] = {}
        queue = deque([(initial_key, 0)])
        queries = 0
        while queue:
            current_key, depth = queue.popleft()
            if depth >= request["budget"]["attempts"]:
                continue
            for action in actions:
                if queries >= request["budget"]["plan_evaluations"]:
                    return failure(request, "budget_exhausted", "Planning evaluation budget exhausted")
                try:
                    result = self._runtime.transition(deepcopy(states[current_key]), deepcopy(action), list(task["allowed_ops"]))
                except PortError as exc:
                    return failure(request, exc.code, exc.message)
                queries += 1
                if not self._verifier.audit_transition(action, task["allowed_ops"], result)["valid"]:
                    return failure(request, "audit_failed", "Planning Runtime failed independent transition audit")
                if not result["accepted"]:
                    continue
                next_state = result["after"]
                next_key = _key(next_state)
                if next_key in states:
                    continue
                states[next_key] = deepcopy(next_state)
                parents[next_key] = current_key, deepcopy(action)
                if self._verifier.check(task, next_state)["success"]:
                    plan: list[Action] = []
                    predicted: list[State] = []
                    cursor = next_key
                    while cursor != initial_key:
                        parent, planned_action = parents[cursor]
                        plan.append(deepcopy(planned_action))
                        predicted.append(deepcopy(states[cursor]))
                        cursor = parent
                    plan.reverse()
                    predicted.reverse()
                    return proposed(request, {"candidate_id": "pending", "actions": plan, "source": "exact_search", "prediction_kind": "exact", "predicted_states": predicted, "confidence": None})
                queue.append((next_key, depth + 1))
        return stop(request)

    def usage(self, request_id: str) -> ProviderUsage | None:
        return None
