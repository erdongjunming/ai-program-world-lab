from __future__ import annotations

from collections.abc import Iterator
from importlib.resources import files
import json
import re
from typing import Any, cast

from jsonschema import Draft202012Validator, ValidationError, validators

from .canonical import MAX_JSON_BYTES, _check_json, canonical_json, state_id
from .ports import PortError
from .types import Decision, JsonValue, Prediction, Task


_SCHEMA: dict[str, Any] = json.loads(files(__package__).joinpath("schema.json").read_text(encoding="utf-8"))
Draft202012Validator.check_schema(_SCHEMA)
_TYPE_CHECKER = Draft202012Validator.TYPE_CHECKER.redefine("integer", lambda _checker, value: type(value) is int)


def _pattern(_validator: Any, pattern: str, instance: object, _schema: dict[str, Any]) -> Iterator[ValidationError]:
    # Python's dollar anchor otherwise accepts a final newline in public IDs.
    if isinstance(instance, str) and re.fullmatch(pattern, instance) is None:
        yield ValidationError(f"String does not fully match {pattern}")


_STRICT_VALIDATOR = validators.extend(Draft202012Validator, validators={"pattern": _pattern}, type_checker=_TYPE_CHECKER)
_VALIDATORS = {name: _STRICT_VALIDATOR({"$ref": f"#/$defs/{name}", "$defs": _SCHEMA["$defs"]}) for name in _SCHEMA["$defs"]}


def _pairs(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise PortError("schema_mismatch", "Duplicate JSON object key")
        result[key] = value
    return result


def _nonfinite(_value: str) -> None:
    raise PortError("schema_mismatch", "JSON numbers must be finite")


def parse_json(text: str) -> JsonValue:
    if type(text) is not str:
        raise PortError("schema_mismatch", "JSON input must be text")
    try:
        if len(text.encode("utf-8")) > MAX_JSON_BYTES:
            raise PortError("schema_mismatch", "JSON exceeds 1 MiB")
        value: JsonValue = json.loads(text, object_pairs_hook=_pairs, parse_constant=_nonfinite)
        _check_json(value)
        return value
    except (ValueError, UnicodeEncodeError, RecursionError) as exc:
        raise PortError("schema_mismatch", "Malformed or excessive UTF-8 JSON") from exc


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PortError("schema_mismatch", message)


def _semantics(type_name: str, value: Any) -> None:
    if type_name == "Task":
        targets = value["goal"]["targets"]
        preserve = value["goal"]["preserve"]
        indices = [target["index"] for target in targets]
        _require(len(indices) == len(set(indices)), "Task targets contain duplicate indices")
        _require(bool(targets or preserve), "Task goal must contain a target or preserve requirement")
        for target in targets:
            if target["index"] in preserve:
                _require(target["value"] == value["initial"]["registers"][target["index"]], "Task target conflicts with preserve requirement")
    elif type_name == "Observation":
        _require(value["state_id"] == state_id(value["state"]), "Observation state_id does not match State")
    elif type_name == "TransitionResult":
        _require((value["error"] is None) == value["accepted"], "Transition accepted/error fields disagree")
        if not value["accepted"]:
            _require(value["before"] == value["after"], "Rejected transition must preserve State")
    elif type_name == "Candidate":
        states = value["predicted_states"]
        if value["prediction_kind"] == "none":
            _require(states is None, "Unpredicted candidate must have null predicted_states")
        else:
            _require(states is not None and len(states) == len(value["actions"]), "Predicted State count must equal action count")
    elif type_name == "Decision":
        status = value["status"]
        candidates = value["candidates"]
        error = value["error"]
        _require((status == "candidates" and bool(candidates) and error is None) or (status == "stop" and not candidates and error is None) or (status == "error" and not candidates and error is not None), "Decision status, candidates and error fields disagree")
        for candidate in candidates:
            _semantics("Candidate", candidate)
    elif type_name == "Prediction":
        if value["status"] == "predicted":
            _require(value["next_state"] is not None and value["error"] is None, "Predicted result requires a State and no error")
        else:
            _require(value["next_state"] is None, "Abstaining prediction requires null next_state")
    elif type_name == "VerificationResult":
        _require(value["success"] == (not value["violations"]), "Verification success and violations disagree")
    elif type_name == "AuditResult":
        _require(value["valid"] == (not value["violations"]), "Audit validity and violations disagree")
    elif type_name == "StepReceipt":
        before, after = value["before"], value["after"]
        _semantics("Observation", before)
        _semantics("Observation", after)
        _require(before["branch_id"] == after["branch_id"], "Receipt cannot switch branches")
        if value["disposition"] == "rejected":
            _require(value["attempt_index"] is None and before == after and value["error"] is not None, "Rejected receipt cannot advance State or revision")
        else:
            _require(value["attempt_index"] is not None and after["revision"] == before["revision"] + 1, "Attempted receipt must advance revision once")
            _require((value["error"] is None) == (value["disposition"] == "applied"), "Receipt disposition and error disagree")
            if value["disposition"] == "invalid":
                _require(before["state"] == after["state"], "Invalid action cannot change State")
    elif type_name == "Snapshot":
        _semantics("Observation", value["observation"])
    elif type_name == "BranchRecord":
        _semantics("Observation", value["latest"])
        _require(value["branch_id"] == value["latest"]["branch_id"], "Branch record and latest Observation disagree")
    elif type_name == "DecisionRequest":
        _semantics("Task", value["task"])
        _semantics("Observation", value["observation"])
        for receipt in value["history"]:
            _semantics("StepReceipt", receipt)
    elif type_name == "RunConfig":
        _semantics("Task", value["task"])
        _require(value["max_api_cost"] is None or value["cost_currency"] is not None, "API cost limit requires a currency")
    elif type_name == "RunSummary":
        _semantics("Observation", value["final_observation"])
        _semantics("VerificationResult", value["final_verification"])
        _require(value["task_id"] == value["final_verification"]["task_id"], "Summary and Verification task IDs disagree")
        _require(value["final_observation"]["state_id"] == value["final_verification"]["state_id"], "Summary State and Verification hashes disagree")
        _require(value["status"] != "success" or value["final_verification"]["success"], "Successful Summary requires successful Verification")
        _semantics("Metrics", value["metrics"])
    elif type_name in ("Metrics", "ProviderUsage"):
        _require(value["cost_amount"] in (None, 0) or value["cost_currency"] is not None, "Positive cost requires a currency")
        if type_name == "Metrics":
            _require(value["action_attempts"] == value["applied_actions"] + value["invalid_actions"], "Metric action counts disagree")
    elif type_name == "RunExport":
        _semantics("Task", value["task"])
        _require(len(value["commands"]) == len(value["receipts"]), "Export Command and Receipt counts disagree")
        for name, nested in (("BranchRecord", value["branches"]), ("Snapshot", value["snapshots"]), ("StepReceipt", value["receipts"])):
            for item in nested:
                _semantics(name, item)
        for command, receipt in zip(value["commands"], value["receipts"]):
            _require(command["run_id"] == receipt["run_id"] == value["run_id"] and command["command_id"] == receipt["command_id"], "Export Command/Receipt identity mismatch")
        if value["final_summary"] is not None:
            _semantics("RunSummary", value["final_summary"])


def validate_object(type_name: str, value: object) -> None:
    if type_name not in _VALIDATORS:
        raise PortError("schema_mismatch", f"Unknown contract type: {type_name}")
    canonical_json(cast(JsonValue, value))
    error = next(_VALIDATORS[type_name].iter_errors(value), None)
    if error is not None:
        location = ".".join(str(part) for part in error.absolute_path) or type_name
        raise PortError("schema_mismatch", f"{location}: {error.message[:1800]}")
    _semantics(type_name, value)


def validate_task(task: Task) -> None:
    validate_object("Task", task)


def validate_decision(decision: Decision) -> None:
    validate_object("Decision", decision)


def validate_prediction(prediction: Prediction) -> None:
    validate_object("Prediction", prediction)
