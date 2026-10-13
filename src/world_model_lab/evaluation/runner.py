from copy import deepcopy

from world_model_lab.contracts import (
    AuditResult, OrchestratorPort, PortError, RunConfig, RunExport, RunSummary,
    RuntimePort, Task, VerifierPort, validate_object,
)

from .replay import replay
from .reporting import write_report


class EvaluationRunner:
    def __init__(self, orchestrators: dict[str, OrchestratorPort], runtime: RuntimePort, verifier: VerifierPort) -> None:
        self._orchestrators = dict(orchestrators)
        self._runtime = runtime
        self._verifier = verifier
        self._completed: list[RunSummary] = []
        self._tasks: dict[str, Task] = {}
        self._planners: dict[str, str] = {}
        self._rejected: dict[str, int] = {}

    @property
    def completed_summaries(self) -> list[RunSummary]:
        return deepcopy(self._completed)

    def evaluate(self, configs: list[RunConfig]) -> list[RunSummary]:
        configs = deepcopy(configs)
        for config in configs:
            validate_object("RunConfig", config)
        if len({config["run_id"] for config in configs}) != len(configs):
            raise PortError("schema_mismatch", "Evaluation requires a unique run_id for every entry")
        for config in configs:
            if config["planner_name"] not in self._orchestrators:
                raise PortError("invalid_argument", f"Unknown evaluation planner: {config['planner_name']}")
        self._completed = []
        for config in configs:
            summary = self._orchestrators[config["planner_name"]].run(deepcopy(config))
            validate_object("RunSummary", summary)
            if summary["run_id"] != config["run_id"] or summary["task_id"] != config["task"]["task_id"]:
                raise PortError("schema_mismatch", "Orchestrator summary does not match evaluation request")
            self._tasks[config["run_id"]] = deepcopy(config["task"])
            self._planners[config["run_id"]] = config["planner_name"]
            self._completed.append(deepcopy(summary))
        return self.completed_summaries

    def replay(self, exported: RunExport) -> AuditResult:
        audit = replay(exported, self._runtime, self._verifier)
        if audit["valid"]:
            self._tasks[exported["run_id"]] = deepcopy(exported["task"])
            self._rejected[exported["run_id"]] = sum(receipt["disposition"] == "rejected" for receipt in exported["receipts"])
        return audit

    def write_report(self, summaries: list[RunSummary], output_dir: str) -> list[str]:
        return write_report(deepcopy(summaries), output_dir, self._tasks, self._planners, self._rejected)
