from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import subprocess
from typing import cast

from world_model_lab.contracts import JsonValue, OrchestratorPort, Provenance, RunConfig, Task, canonical_json, contract_digest
from world_model_lab.env.runtime import RegisterRuntime
from world_model_lab.evaluation.runner import EvaluationRunner
from world_model_lab.orchestration.runner import RunOrchestrator
from world_model_lab.planning.factories import OfflineDecisionFactory
from world_model_lab.storage.sqlite_store import SQLiteStore
from world_model_lab.verification.verifier import IndependentVerifier


DEMO_TASK: Task = dict(schema_version='1.0.0', task_id='swap-demo-001', family='swap',
    initial=dict(env_version='reg4/1.0.0', registers=[1, 2, 3, 4]),
    goal=dict(targets=[dict(index=0, value=2), dict(index=1, value=1)], preserve=[2, 3]),
    allowed_ops=['SWAP'], max_attempts=20, max_decisions=20, max_proposals=40,
    max_plan_evaluations=5000, seed=42)


def demo_task() -> Task:
    return deepcopy(DEMO_TASK)


def git_revision() -> str:
    root = Path(__file__).resolve().parents[3]
    if not (root / '.git').exists():
        return 'uncommitted'
    try:
        dirty = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'],
                               capture_output=True, text=True, check=True, timeout=5)
        if dirty.stdout:
            return 'uncommitted'
        return subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, check=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 'uncommitted'


def make_config(run_id: str, task: Task, planner: str) -> RunConfig:
    return dict(run_id=run_id, task=deepcopy(task), planner_name=planner, run_timeout_ms=30000,
                provider_timeout_ms=1000, max_provider_calls=0, max_api_cost=None, cost_currency=None)


def make_provenance(task_digest: str) -> Provenance:
    return dict(git_commit=git_revision(), contract_digest=contract_digest(),
                task_set_digest=task_digest, env_version='reg4/1.0.0', seed=42,
                provider=None, model=None, config_digest='sha256:'+'0'*64)


def task_digest(task: Task) -> str:
    return 'sha256:' + sha256((canonical_json(cast(JsonValue, task))+'\n').encode()).hexdigest()


def assemble(db_path: str, digest: str) -> tuple[SQLiteStore, EvaluationRunner, dict[str, OrchestratorPort]]:
    runtime = RegisterRuntime()
    verifier = IndependentVerifier()
    store = SQLiteStore(db_path)
    factory = OfflineDecisionFactory(verifier)
    orchestrators: dict[str, OrchestratorPort] = {
        name: RunOrchestrator(runtime, verifier, store, factory, make_provenance(digest))
        for name in ('random', 'heuristic', 'exact_search')}
    evaluator = EvaluationRunner(orchestrators, runtime, verifier)
    return store, evaluator, orchestrators


def snapshot_example(db_path: str) -> tuple[SQLiteStore, EvaluationRunner]:
    store, evaluator, _ = assemble(db_path, task_digest(DEMO_TASK))
    try:
        store.create_run('snapshot-demo', demo_task(), 'parent')
        store.create_snapshot('snapshot-demo', 'parent', 'initial')
        runtime = RegisterRuntime()
        for branch, left, right in [('parent', 0, 1), ('child', 2, 3)]:
            if branch == 'child':
                store.fork('snapshot-demo', 'initial', 'child')
                store.record_control('snapshot-demo', 'branch_selected', {'branch_id': 'child'})
            store.execute(dict(schema_version='1.0.0', run_id='snapshot-demo',
                command_id=f'{branch}-command', branch_id=branch, expected_revision=0,
                action={'op': 'SWAP', 'left': left, 'right': right}), runtime)
        return store, evaluator
    except BaseException:
        store.close()
        raise
