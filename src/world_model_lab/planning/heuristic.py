from copy import deepcopy

from world_model_lab.contracts import (
    Action, Decision, DecisionRequest, ProviderUsage, State, Task,
    VerifierPort, validate_object,
)
from .random_policy import enumerate_actions, failure, proposed, stop


class HeuristicPlanner:
    def __init__(self, verifier: VerifierPort) -> None:
        self._verifier = verifier

    @staticmethod
    def _requirements(task: Task) -> dict[int, int]:
        requirements = {target["index"]: target["value"] for target in task["goal"]["targets"]}
        requirements.update({index: task["initial"]["registers"][index] for index in task["goal"]["preserve"]})
        return requirements

    def _distance(self, task: Task, state: State) -> int:
        return sum(abs(state["registers"][index] - value) for index, value in self._requirements(task).items())

    def decide(self, request: DecisionRequest) -> Decision:
        validate_object("DecisionRequest", request)
        task, state = request["task"], request["observation"]["state"]
        if self._verifier.check(task, state)["success"]:
            return stop(request)
        if request["budget"]["attempts"] == 0 or request["budget"]["proposals"] == 0:
            return failure(request, "budget_exhausted", "No action or proposal budget remains")
        action: Action | None = None
        goals = self._requirements(task)
        index = next(index for index in sorted(goals) if state["registers"][index] != goals[index])
        if "SET" in task["allowed_ops"]:
            action = {"op": "SET", "index": index, "value": goals[index]}
        elif "ADD" in task["allowed_ops"]:
            action = {"op": "ADD", "index": index, "delta": max(-2, min(2, goals[index] - state["registers"][index]))}
        else:
            distance = self._distance(task, state)
            for candidate in enumerate_actions(task["allowed_ops"]):
                predicted = deepcopy(state)
                if candidate["op"] == "COPY":
                    predicted["registers"][candidate["target"]] = state["registers"][candidate["source"]]
                elif candidate["op"] == "SWAP":
                    left, right = candidate["left"], candidate["right"]
                    predicted["registers"][left], predicted["registers"][right] = state["registers"][right], state["registers"][left]
                if self._distance(task, predicted) < distance:
                    action = candidate
                    break
        if action is None:
            return stop(request)
        return proposed(request, {"candidate_id": "pending", "actions": [action], "source": "heuristic", "prediction_kind": "none", "predicted_states": None, "confidence": None})

    def usage(self, request_id: str) -> ProviderUsage | None:
        return None
