from world_model_lab.contracts import (
    DecisionPort, PortError, RunConfig, RuntimePort, VerifierPort,
    WorldModelPort, validate_object,
)
from .exact_search import ExactSearchPlanner
from .heuristic import HeuristicPlanner
from .random_policy import RandomPlanner


class OfflineDecisionFactory:
    def __init__(self, verifier: VerifierPort) -> None:
        self._verifier = verifier

    def build(self, config: RunConfig, runtime: RuntimePort, world_model: WorldModelPort | None) -> DecisionPort:
        validate_object("RunConfig", config)
        if config["planner_name"] == "random":
            return RandomPlanner()
        if config["planner_name"] == "heuristic":
            return HeuristicPlanner(self._verifier)
        if config["planner_name"] == "exact_search":
            return ExactSearchPlanner(runtime, self._verifier)
        raise PortError("invalid_argument", f"Unknown offline planner: {config['planner_name']}")
