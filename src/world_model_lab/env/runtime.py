from copy import deepcopy
from typing import cast

from world_model_lab.contracts import (
    ErrorCode, Operation, PortError, State, TransitionResult, validate_object,
)


_FIELDS = {"SET": ("index", "value"), "ADD": ("index", "delta"), "COPY": ("source", "target"), "SWAP": ("left", "right")}


class RegisterRuntime:
    def transition(self, state: State, action: object, allowed_ops: list[Operation]) -> TransitionResult:
        validate_object("State", state)
        if type(allowed_ops) is not list or not 1 <= len(allowed_ops) <= 4:
            raise PortError("schema_mismatch", "allowed_ops must be a nonempty list of operations")
        for operation in allowed_ops:
            validate_object("Operation", operation)
        if len(set(allowed_ops)) != len(allowed_ops):
            raise PortError("schema_mismatch", "allowed_ops contains duplicate operations")

        before = deepcopy(state)
        after = deepcopy(state)

        def failed(code: ErrorCode, message: str) -> TransitionResult:
            return {"before": before, "after": after, "accepted": False, "error": {"code": code, "message": message}}

        if type(action) is not dict:
            return failed("malformed_action", "Action must be a JSON object")
        values = cast(dict[str, object], action)
        op = values.get("op")
        if type(op) is not str or op not in _FIELDS:
            return failed("malformed_action", "Unknown or missing operation")
        name = op
        fields = _FIELDS[name]
        if set(values) != {"op", *fields} or any(type(values.get(field)) is not int for field in fields):
            return failed("malformed_action", "Action fields or integer types are malformed")
        arguments = {field: cast(int, values[field]) for field in fields}
        for field, value in arguments.items():
            lower, upper = (-8, 8) if field == "value" else (-2, 2) if field == "delta" else (0, 3)
            if not lower <= value <= upper:
                return failed("invalid_argument", f"Action argument {field} is out of range")
        if name not in allowed_ops:
            return failed("action_forbidden", "Operation is forbidden by the task")

        registers = after["registers"]
        if name == "SET":
            registers[arguments["index"]] = arguments["value"]
        elif name == "ADD":
            index = arguments["index"]
            registers[index] = min(8, max(-8, registers[index] + arguments["delta"]))
        elif name == "COPY":
            registers[arguments["target"]] = registers[arguments["source"]]
        else:
            left, right = arguments["left"], arguments["right"]
            registers[left], registers[right] = registers[right], registers[left]
        return {"before": before, "after": after, "accepted": True, "error": None}
