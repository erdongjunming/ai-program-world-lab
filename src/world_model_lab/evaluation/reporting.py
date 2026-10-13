from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
import math
from typing import Any, cast

from world_model_lab.contracts import JsonValue, PortError, RunSummary, Task, canonical_json, validate_object


def _optional_totals(values: list[int | float | None]) -> dict[str, int | float | None]:
    known = [value for value in values if value is not None]
    unknown = len(values) - len(known)
    return {"total": None if unknown else sum(known), "known_total": sum(known), "known_runs": len(known), "unknown_runs": unknown}


def _stats(summaries: list[RunSummary], rejected: dict[str, int]) -> dict[str, Any]:
    walls = sorted(summary["metrics"]["wall_ms"] for summary in summaries)
    count = len(summaries)
    currencies: dict[str, list[float | None]] = defaultdict(list)
    for summary in summaries:
        metric = summary["metrics"]
        currencies[metric["cost_currency"] or "unspecified"].append(metric["cost_amount"])
    successes = sum(summary["status"] == "success" for summary in summaries)
    return {
        "runs": count, "successes": successes, "success_rate": successes / count if count else None,
        "statuses": dict(sorted(Counter(summary["status"] for summary in summaries).items())),
        "action_attempts": sum(summary["metrics"]["action_attempts"] for summary in summaries),
        "applied_actions": sum(summary["metrics"]["applied_actions"] for summary in summaries),
        "invalid_actions": sum(summary["metrics"]["invalid_actions"] for summary in summaries),
        "rejected_actions": _optional_totals([rejected.get(summary["run_id"]) for summary in summaries]),
        "decision_calls": sum(summary["metrics"]["decision_calls"] for summary in summaries),
        "proposal_count": sum(summary["metrics"]["proposal_count"] for summary in summaries),
        "exact_queries": sum(summary["metrics"]["exact_queries"] for summary in summaries),
        "model_queries": sum(summary["metrics"]["model_queries"] for summary in summaries),
        "cache_hits": sum(summary["metrics"]["cache_hits"] for summary in summaries),
        "provider_calls": sum(summary["metrics"]["provider_calls"] for summary in summaries),
        "provider_ms": sum(summary["metrics"]["provider_ms"] for summary in summaries),
        "wall_ms_median": median(walls) if walls else None,
        "wall_ms_p95": walls[max(0, math.ceil(0.95 * count) - 1)] if walls else None,
        "input_tokens": _optional_totals([summary["metrics"]["input_tokens"] for summary in summaries]),
        "output_tokens": _optional_totals([summary["metrics"]["output_tokens"] for summary in summaries]),
        "costs": {currency: _optional_totals(amounts) for currency, amounts in sorted(currencies.items())},
    }


def write_report(summaries: list[RunSummary], output_dir: str, tasks: dict[str, Task], planners: dict[str, str], rejected: dict[str, int]) -> list[str]:
    for summary in summaries:
        validate_object("RunSummary", summary)
    if len({summary["run_id"] for summary in summaries}) != len(summaries):
        raise PortError("schema_mismatch", "Report contains duplicate run_id values")
    destination = Path(output_dir)
    paths = [destination / name for name in ("summary.json", "runs.jsonl", "report.md")]
    if any(path.exists() for path in paths):
        raise PortError("storage_error", "Report output files already exist")
    overall = _stats(summaries, rejected)
    groups: dict[tuple[str, str, str], list[RunSummary]] = defaultdict(list)
    for summary in summaries:
        run_id = summary["run_id"]
        task = tasks.get(run_id)
        family = task["family"] if task is not None else "unknown"
        # Public v1 carries goal requirements, but no private shortest-path difficulty.
        size = str(len(task["goal"]["targets"]) + len(task["goal"]["preserve"])) if task is not None else "unknown"
        groups[(planners.get(run_id, "unknown"), family, size)].append(summary)
    overall["groups"] = [{"planner": planner, "family": family, "goal_requirements": size, "difficulty": "unknown", **_stats(group, rejected)} for (planner, family, size), group in sorted(groups.items())]
    overall["provenance"] = [{"run_id": summary["run_id"], **summary["provenance"]} for summary in summaries]
    overall["reproducibility"] = "uncommitted" if any(summary["provenance"]["git_commit"] == "uncommitted" for summary in summaries) else "recorded_commits"
    lines = ["# Offline Evaluation Report", "", f"Runs: {overall['runs']}; successes: {overall['successes']}; success rate: {overall['success_rate']}", f"Statuses: {canonical_json(cast(JsonValue, overall['statuses']))}", f"Source: {overall['reproducibility']}", "", "| Planner | Family | Goal requirements | Runs | Successes | Invalid | Exact queries | Model queries | Median ms | P95 ms |", "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for group in overall["groups"]:
        lines.append("| " + " | ".join(str(group[key]) for key in ("planner", "family", "goal_requirements", "runs", "successes", "invalid_actions", "exact_queries", "model_queries", "wall_ms_median", "wall_ms_p95")) + " |")
    lines.extend(["", f"Rejected actions: {canonical_json(cast(JsonValue, overall['rejected_actions']))}", f"Input tokens: {canonical_json(cast(JsonValue, overall['input_tokens']))}", f"Output tokens: {canonical_json(cast(JsonValue, overall['output_tokens']))}", f"Costs by currency: {canonical_json(cast(JsonValue, overall['costs']))}", "", "Unknown usage remains null. Goal requirement count is a public structural stratum; shortest-path difficulty is unavailable in RunSummary. Rejected counts require a successfully replayed RunExport.", "", "## Provenance", ""])
    for summary in summaries:
        lines.append(f"- {summary['run_id']}: {canonical_json(cast(JsonValue, summary['provenance']))}")
    contents = [canonical_json(cast(JsonValue, overall)) + "\n", "".join(canonical_json(cast(JsonValue, summary)) + "\n" for summary in summaries), "\n".join(lines) + "\n"]
    try:
        destination.mkdir(parents=True, exist_ok=True)
        for path, content in zip(paths, contents):
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
    except OSError as error:
        raise PortError("storage_error", f"Cannot write evaluation report: {error}") from error
    return [str(path.resolve()) for path in paths]
