from world_model_lab.contracts import (
    DecisionFactoryPort, DecisionPort, EvaluationPort, OrchestratorPort,
    RuntimePort, StorePort, TaskRepositoryPort, VerifierPort,
)
from world_model_lab.cli.assembly import make_provenance
from world_model_lab.env.runtime import RegisterRuntime
from world_model_lab.evaluation.runner import EvaluationRunner
from world_model_lab.orchestration.runner import RunOrchestrator
from world_model_lab.planning.factories import OfflineDecisionFactory
from world_model_lab.planning.heuristic import HeuristicPlanner
from world_model_lab.storage.sqlite_store import SQLiteStore
from world_model_lab.tasks.repository import JsonTaskRepository
from world_model_lab.verification.verifier import IndependentVerifier


def test_ports() -> None:
    runtime: RuntimePort = RegisterRuntime()
    verifier: VerifierPort = IndependentVerifier()
    store: StorePort = SQLiteStore(':memory:')
    factory: DecisionFactoryPort = OfflineDecisionFactory(verifier)
    planner: DecisionPort = HeuristicPlanner(verifier)
    orchestrator: OrchestratorPort = RunOrchestrator(runtime, verifier, store, factory,
        make_provenance('sha256:'+'0'*64))
    evaluation: EvaluationPort = EvaluationRunner({'heuristic': orchestrator}, runtime, verifier)
    repository: TaskRepositoryPort = JsonTaskRepository('tasks/public/smoke.jsonl')
    assert planner.usage('request') is None
    assert repository.list_ids()
    assert evaluation is not None
    store.close()
