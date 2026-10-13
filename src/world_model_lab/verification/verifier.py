from copy import deepcopy
from typing import cast

from world_model_lab.contracts import (
    AuditResult, ErrorCode, Operation, PortError, State, Task,
    TransitionResult, VerificationResult, Violation, state_id, validate_object,
    validate_task,
)


class IndependentVerifier:
    def check(self, task: Task, state: State) -> VerificationResult:
        validate_task(task)
        validate_object("State", state)
        violations: list[Violation] = []
        for target in task["goal"]["targets"]:
            index = target["index"]
            if state["registers"][index] != target["value"]:
                violations.append({"code": "target_mismatch", "index": index, "expected": target["value"], "actual": state["registers"][index]})
        for index in task["goal"]["preserve"]:
            expected = task["initial"]["registers"][index]
            if state["registers"][index] != expected:
                violations.append({"code": "preserve_violation", "index": index, "expected": expected, "actual": state["registers"][index]})
        violations.sort(key=lambda item: (item["code"], item["index"]))
        return {"schema_version": "1.0.0", "task_id": task["task_id"], "state_id": state_id(state), "success": not violations, "violations": violations}

    def audit_transition(self, action: object, allowed_ops: list[Operation], result: TransitionResult) -> AuditResult:
        if type(allowed_ops) is not list or not 1 <= len(allowed_ops) <= 4:
            raise PortError("schema_mismatch", "allowed_ops must contain one to four operations")
        for operation in allowed_ops:
            validate_object("Operation", operation)
        if len(set(allowed_ops)) != len(allowed_ops):
            raise PortError("schema_mismatch", "allowed_ops contains duplicates")
        try:
            validate_object("TransitionResult", result)
        except PortError as exc:
            return {"valid": False, "violations": [f"invalid_transition_result: {exc.message}"]}

        expected = deepcopy(result["before"])
        expected_error: ErrorCode | None = None
        specification = {
            "SET": {"index": (0, 3), "value": (-8, 8)},
            "ADD": {"index": (0, 3), "delta": (-2, 2)},
            "COPY": {"source": (0, 3), "target": (0, 3)},
            "SWAP": {"left": (0, 3), "right": (0, 3)},
        }
        arguments: dict[str, int] = {}
        op = ""
        if type(action) is not dict:
            expected_error = "malformed_action"
        else:
            fields = cast(dict[str, object], action)
            raw_operation = fields.get("op")
            if type(raw_operation) is not str or raw_operation not in specification:
                expected_error = "malformed_action"
            else:
                op = raw_operation
                limits = specification[op]
                if set(fields) != {"op", *limits} or any(type(fields.get(name)) is not int for name in limits):
                    expected_error = "malformed_action"
                else:
                    arguments = {name: cast(int, fields[name]) for name in limits}
                    if any(not lower <= arguments[name] <= upper for name, (lower, upper) in limits.items()):
                        expected_error = "invalid_argument"
                    elif op not in allowed_ops:
                        expected_error = "action_forbidden"
        if expected_error is None:
            registers = expected["registers"]
            if op == "SET":
                registers[arguments["index"]] = arguments["value"]
            elif op == "ADD":
                index = arguments["index"]
                total = registers[index] + arguments["delta"]
                registers[index] = 8 if total > 8 else -8 if total < -8 else total
            elif op == "COPY":
                registers[arguments["target"]] = result["before"]["registers"][arguments["source"]]
            else:
                left, right = arguments["left"], arguments["right"]
                registers[left] = result["before"]["registers"][right]
                registers[right] = result["before"]["registers"][left]
        violations: list[str] = []
        if result["accepted"] != (expected_error is None):
            violations.append("accepted_mismatch")
        actual_error = None if result["error"] is None else result["error"]["code"]
        if actual_error != expected_error:
            violations.append("error_code_mismatch")
        if result["after"] != expected:
            violations.append("state_effect_mismatch")
        return {"valid": not violations, "violations": sorted(violations)}
