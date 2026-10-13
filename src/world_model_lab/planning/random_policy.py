from copy import deepcopy
import hashlib
import random

from world_model_lab.contracts import (
    Action, Candidate, Decision, DecisionRequest, ErrorCode, Operation,
    ProviderUsage, validate_object,
)


def enumerate_actions(allowed_ops: list[Operation]) -> list[Action]:
    actions: list[Action] = []
    if "SET" in allowed_ops:
        actions.extend({"op": "SET", "index": index, "value": value} for index in range(4) for value in range(-8, 9))
    if "ADD" in allowed_ops:
        actions.extend({"op": "ADD", "index": index, "delta": delta} for index in range(4) for delta in range(-2, 3))
    if "COPY" in allowed_ops:
        actions.extend({"op": "COPY", "source": source, "target": target} for source in range(4) for target in range(4))
    if "SWAP" in allowed_ops:
        actions.extend({"op": "SWAP", "left": left, "right": right} for left in range(4) for right in range(4))
    return actions


def stop(request: DecisionRequest) -> Decision:
    return {"schema_version": "1.0.0", "request_id": request["request_id"], "status": "stop", "candidates": [], "error": None}


def failure(request: DecisionRequest, code: ErrorCode, message: str) -> Decision:
    return {"schema_version": "1.0.0", "request_id": request["request_id"], "status": "error", "candidates": [], "error": {"code": code, "message": message}}


def proposed(request: DecisionRequest, candidate: Candidate) -> Decision:
    candidate["candidate_id"] = candidate["source"] + "-" + hashlib.sha256(request["request_id"].encode("ascii")).hexdigest()[:24]
    return {"schema_version": "1.0.0", "request_id": request["request_id"], "status": "candidates", "candidates": [deepcopy(candidate)], "error": None}


class RandomPlanner:
    def decide(self, request: DecisionRequest) -> Decision:
        validate_object("DecisionRequest", request)
        task = request['task']
        registers = request['observation']['state']['registers']
        if (all(registers[t['index']] == t['value'] for t in task['goal']['targets'])
                and all(registers[i] == task['initial']['registers'][i] for i in task['goal']['preserve'])):
            return stop(request)
        if request["budget"]["attempts"] == 0 or request["budget"]["proposals"] == 0:
            return failure(request, "budget_exhausted", "No action or proposal budget remains")
        actions = enumerate_actions(request["task"]["allowed_ops"])
        rng = random.Random(request["task"]["seed"])
        selected = actions[0]
        for _ in range(len(request["history"]) + 1):
            selected = rng.choice(actions)
        return proposed(request, {"candidate_id": "pending", "actions": [selected], "source": "random", "prediction_kind": "none", "predicted_states": None, "confidence": None})

    def usage(self, request_id: str) -> ProviderUsage | None:
        return None
