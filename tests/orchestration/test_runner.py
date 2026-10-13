import copy
import json
from pathlib import Path

import pytest

from world_model_lab.contracts import PortError
from world_model_lab.env.runtime import RegisterRuntime
from world_model_lab.orchestration.runner import RunOrchestrator
from world_model_lab.storage.sqlite_store import SQLiteStore
from world_model_lab.verification.verifier import IndependentVerifier


def task():
    return json.loads(Path('contracts/v1/golden.json').read_text(encoding='utf-8'))['task']


def config(t):
    return dict(run_id='run-test', task=t, planner_name='scripted', run_timeout_ms=10000,
                provider_timeout_ms=1000, max_provider_calls=0, max_api_cost=None, cost_currency=None)


def provenance():
    return dict(git_commit='uncommitted', contract_digest='sha256:' + '0'*64,
                task_set_digest='sha256:' + '0'*64, env_version='reg4/1.0.0', seed=42,
                provider=None, model=None, config_digest='sha256:' + '0'*64)


class Scripted:
    def __init__(self, action, prediction=None):
        self.action = action
        self.prediction = prediction

    def decide(self, request):
        return dict(schema_version='1.0.0', request_id=request['request_id'], status='candidates',
                    error=None, candidates=[dict(candidate_id='c1', actions=[copy.deepcopy(self.action)],
                    source='llm', prediction_kind='none' if self.prediction is None else 'learned',
                    predicted_states=None if self.prediction is None else [copy.deepcopy(self.prediction)],
                    confidence=None)])

    def usage(self, request_id):
        return None


class Factory:
    def __init__(self, planner):
        self.planner = planner

    def build(self, config, runtime, world_model):
        return self.planner


def run(tmp_path, planner, t=None, runtime=None):
    store = SQLiteStore(str(tmp_path / 'run.sqlite'))
    try:
        runner = RunOrchestrator(runtime or RegisterRuntime(), IndependentVerifier(), store,
                                 Factory(planner), provenance())
        result = runner.run(config(t or task()))
        return result, store.export_run('run-test')
    finally:
        store.close()


def test_last_allowed_action_can_succeed(tmp_path):
    t = task()
    t['max_attempts'] = 1
    result, exported = run(tmp_path, Scripted(dict(op='SWAP', left=0, right=1)), t)
    assert result['status'] == 'success'
    assert result['final_observation']['state']['registers'] == [2, 1, 3, 4]
    assert result['metrics']['action_attempts'] == 1
    assert result['metrics']['exact_queries'] == 0
    assert exported['final_summary'] == result


def test_prediction_does_not_prove_success(tmp_path):
    t = task()
    t['allowed_ops'] = ['ADD']
    t['max_attempts'] = 2
    prediction = dict(env_version='reg4/1.0.0', registers=[2, 1, 3, 4])
    result, _ = run(tmp_path, Scripted(dict(op='ADD', index=0, delta=0), prediction), t)
    assert result['status'] == 'exhausted'
    assert not result['final_verification']['success']
    assert result['metrics']['proposal_count'] == 2


def test_forbidden_candidates_consume_proposals_without_execution(tmp_path):
    t = task()
    t['max_decisions'] = 2
    result, _ = run(tmp_path, Scripted(dict(op='SET', index=0, value=2)), t)
    assert result['status'] == 'exhausted'
    assert result['metrics']['action_attempts'] == 0
    assert result['metrics']['proposal_count'] == 2


def test_broken_runtime_cannot_report_success(tmp_path):
    class Broken:
        def transition(self, state, action, allowed_ops):
            return dict(before=copy.deepcopy(state), after=dict(env_version='reg4/1.0.0',
                        registers=[2, 1, 0, 4]), accepted=True, error=None)
    result, _ = run(tmp_path, Scripted(dict(op='SWAP', left=0, right=1)), runtime=Broken())
    assert result['status'] == 'audit_failed'


def test_budget_meter_is_shared_between_exact_and_model(tmp_path):
    from world_model_lab.orchestration.metering import MeteredRuntime, MeteredWorldModel
    store = SQLiteStore(str(tmp_path / 'meter.sqlite'))
    t = task()
    t['max_plan_evaluations'] = 5
    store.create_run('r1', t, 'main')
    exact = MeteredRuntime(RegisterRuntime(), store, 'r1', lambda: None)
    class Model:
        def predict(self, state, action):
            return dict(schema_version='1.0.0', model_id='m', model_version='1.0.0',
                        env_version='reg4/1.0.0', state_id='sha256:'+'0'*64, action=action,
                        status='abstain', next_state=None, confidence=None,
                        error=dict(code='prediction_unavailable', message='unknown'))
    model = MeteredWorldModel(Model(), store, 'r1', lambda: None)
    for _ in range(3):
        exact.transition(t['initial'], dict(op='ADD', index=0, delta=0), ['ADD'])
    for _ in range(2):
        model.predict(t['initial'], dict(op='ADD', index=0, delta=0))
    with pytest.raises(PortError, match='budget'):
        exact.transition(t['initial'], dict(op='ADD', index=0, delta=0), ['ADD'])
    assert store.usage('r1')['exact_queries'] == 3
    assert store.usage('r1')['model_queries'] == 2
    store.close()


@pytest.mark.parametrize('fault', ['request_id', 'structure', 'oversize'])
def test_bad_decisions_cannot_execute(tmp_path, fault):
    class Bad(Scripted):
        def decide(self, request):
            decision = super().decide(request)
            if fault == 'request_id':
                decision['request_id'] = 'unrelated'
            elif fault == 'structure':
                decision['candidates'][0]['actions'][0]['debug'] = True
            else:
                decision['candidates'] *= 9
            return decision
    result, _ = run(tmp_path, Bad(dict(op='SWAP', left=0, right=1)))
    assert result['status'] == 'provider_error'
    assert result['metrics']['action_attempts'] == 0
    assert result['metrics']['proposal_count'] == (9 if fault == 'oversize' else 1)


def test_proposal_overflow_saturates_and_rejects_entire_batch(tmp_path):
    class Many(Scripted):
        def decide(self, request):
            decision = super().decide(request)
            decision['candidates'] *= 2
            return decision
    t = task()
    t['max_proposals'] = 1
    result, _ = run(tmp_path, Many(dict(op='SWAP', left=0, right=1)), t)
    assert result['status'] == 'exhausted'
    assert result['metrics']['proposal_count'] == 1
    assert result['metrics']['action_attempts'] == 0


def test_usage_recorded_when_provider_throws(tmp_path):
    class Failing(Scripted):
        def decide(self, request):
            raise PortError('provider_unavailable', 'offline failure')
        def usage(self, request_id):
            return dict(provider_calls=1, input_tokens=None, output_tokens=None,
                        provider_ms=10.0, cost_amount=None, cost_currency=None)
    result, exported = run(tmp_path, Failing(dict(op='SWAP', left=0, right=1)))
    assert result['status'] == 'provider_error'
    assert result['metrics']['decision_calls'] == 1
    assert result['metrics']['provider_calls'] == 1
    assert result['metrics']['input_tokens'] is None
    assert result['metrics']['cost_amount'] is None
    assert any(e['kind'] == 'provider_usage' for e in exported['control_events'])


def test_audit_failure_has_priority_over_goal_success(tmp_path):
    class FalseRuntime:
        def transition(self, state, action, allowed_ops):
            return dict(before=copy.deepcopy(state), after=dict(env_version='reg4/1.0.0',
                        registers=[2, 1, 3, 4]), accepted=True, error=None)
    t = task()
    t['allowed_ops'] = ['ADD']
    result, _ = run(tmp_path, Scripted(dict(op='ADD', index=0, delta=0)), t, FalseRuntime())
    assert result['status'] == 'audit_failed'
    assert result['final_verification']['success']


def test_initial_success_uses_zero_decisions(tmp_path):
    t = task()
    t['initial']['registers'] = [2, 1, 3, 4]
    result, _ = run(tmp_path, Scripted(dict(op='SWAP', left=0, right=1)), t)
    assert result['status'] == 'success'
    assert result['metrics']['decision_calls'] == 0


def test_interrupt_during_execution_rolls_back_and_finishes_cancelled(tmp_path):
    class InterruptedRuntime:
        def transition(self, state, action, allowed_ops):
            raise KeyboardInterrupt

    result, exported = run(tmp_path, Scripted(dict(op='SWAP', left=0, right=1)),
                           runtime=InterruptedRuntime())
    assert result['status'] == 'cancelled'
    assert result['metrics']['action_attempts'] == 0
    assert exported['final_summary'] == result
    assert exported['receipts'] == []


def test_usage_error_cannot_overwrite_cancellation(tmp_path):
    class InterruptedPlanner(Scripted):
        def decide(self, request):
            raise KeyboardInterrupt

        def usage(self, request_id):
            raise PortError('provider_unavailable', 'usage is unavailable')

    result, exported = run(tmp_path, InterruptedPlanner(dict(op='SWAP', left=0, right=1)))
    assert result['status'] == 'cancelled'
    assert exported['final_summary'] == result


def test_malformed_runtime_result_is_audit_failure(tmp_path):
    class BrokenRuntime:
        def transition(self, state, action, allowed_ops):
            return dict(before=state, after=state, accepted=True)

    result, exported = run(tmp_path, Scripted(dict(op='SWAP', left=0, right=1)), runtime=BrokenRuntime())
    assert result['status'] == 'audit_failed'
    assert result['metrics']['action_attempts'] == 0
    assert exported['receipts'] == []


def test_branch_history_excludes_parent_future(tmp_path):
    from world_model_lab.orchestration.runner import branch_history
    store = SQLiteStore(str(tmp_path / 'ancestry.sqlite'))
    try:
        store.create_run('r', task(), 'main')
        store.create_snapshot('r', 'main', 's')
        store.execute(dict(schema_version='1.0.0', run_id='r', command_id='parent-future',
                           branch_id='main', expected_revision=0,
                           action=dict(op='SWAP', left=0, right=1)), RegisterRuntime())
        store.fork('r', 's', 'child')
        assert branch_history(store.export_run('r'), 'child') == []
    finally:
        store.close()
