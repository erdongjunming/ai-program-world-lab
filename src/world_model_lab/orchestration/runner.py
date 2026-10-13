from copy import deepcopy
from hashlib import sha256
from time import monotonic
from typing import Literal, cast

from world_model_lab.contracts import (
    Command, DecisionFactoryPort, DecisionPort, DecisionRequest,
    JsonValue, Metrics, PortError, Provenance, ProviderUsage, RunConfig,
    RunExport, RunSummary, RuntimePort, StepReceipt, StorePort,
    TransitionResult, VerifierPort, WorldModelPort,
)
from world_model_lab.contracts.canonical import canonical_json
from world_model_lab.contracts.validation import validate_decision, validate_object
from .metering import MeteredRuntime, MeteredWorldModel


def branch_history(exported: RunExport, branch_id: str) -> list[StepReceipt]:
    branches = {b['branch_id']: b for b in exported['branches']}
    snapshots = {s['snapshot_id']: s for s in exported['snapshots']}

    def collect(branch: str, revision: int) -> list[StepReceipt]:
        parent = branches[branch]['parent_snapshot_id']
        history: list[StepReceipt] = []
        if parent is not None:
            observation = snapshots[parent]['observation']
            history = collect(observation['branch_id'], observation['revision'])
        history.extend(deepcopy(r) for r in exported['receipts']
                       if r['disposition'] != 'rejected' and r['after']['branch_id'] == branch
                       and r['after']['revision'] <= revision)
        return history

    return collect(branch_id, branches[branch_id]['latest']['revision'])


class RunOrchestrator:
    def __init__(self, runtime: RuntimePort, verifier: VerifierPort,
                 store: StorePort, decision_factory: DecisionFactoryPort,
                 provenance: Provenance, world_model: WorldModelPort | None = None) -> None:
        self._runtime = runtime
        self._verifier = verifier
        self._store = store
        self._factory = decision_factory
        self._provenance = deepcopy(provenance)
        self._world_model = world_model

    def run(self, config: RunConfig) -> RunSummary:
        validate_object('RunConfig', config)
        config = deepcopy(config)
        start = monotonic()
        deadline = start + config['run_timeout_ms'] / 1000
        run_id = config['run_id']
        task = config['task']
        branch_id = 'main'
        observation = self._store.create_run(run_id, task, branch_id)
        provider_usages: list[ProviderUsage] = []
        missing_usage = 0

        def check_deadline() -> None:
            if monotonic() >= deadline:
                raise PortError('budget_exhausted', 'Run time budget exhausted')

        metered = MeteredRuntime(self._runtime, self._store, run_id, check_deadline)
        model = (MeteredWorldModel(self._world_model, self._store, run_id, check_deadline)
                 if self._world_model is not None else None)
        verification = self._verifier.check(deepcopy(task), deepcopy(observation['state']))
        outcome: Literal['success', 'failed', 'exhausted', 'provider_error', 'cancelled', 'audit_failed']
        outcome = 'success' if verification['success'] else 'failed'
        planner: DecisionPort | None = None
        try:
            if not verification['success']:
                planner = self._factory.build(deepcopy(config), metered, model)
            while not verification['success']:
                check_deadline()
                remaining = self._store.remaining(run_id)
                if not all(remaining[k] > 0 for k in ('attempts', 'decisions', 'proposals')):
                    outcome = 'exhausted'
                    break
                if not self._store.reserve_budget(run_id, 'decision_calls', 1):
                    outcome = 'exhausted'
                    break
                request_id = f"request-{self._store.usage(run_id)['decision_calls']}"
                request: DecisionRequest = dict(
                    schema_version='1.0.0', request_id=request_id, task=deepcopy(task),
                    observation=deepcopy(observation), budget=self._store.remaining(run_id),
                    history=branch_history(self._store.export_run(run_id), branch_id))
                assert planner is not None
                decision_failure: BaseException | None = None
                try:
                    decision = planner.decide(deepcopy(request))
                except BaseException as error:
                    decision_failure = error
                    raise
                finally:
                    usage_failure: Exception | None = None
                    try:
                        usage = planner.usage(request_id)
                        if usage is not None:
                            validate_object('ProviderUsage', usage)
                    except Exception as error:
                        usage = None
                        usage_failure = error
                    if usage is not None:
                        provider_usages.append(deepcopy(usage))
                    elif self._provenance['provider'] is not None or usage_failure is not None:
                        missing_usage += 1
                    if usage is not None or self._provenance['provider'] is not None or usage_failure is not None:
                        self._store.record_control(run_id, 'provider_usage',
                            {'request_id': request_id, 'usage': cast(JsonValue, deepcopy(usage))})
                    if usage_failure is not None and decision_failure is None:
                        raise PortError('provider_protocol', 'Provider usage unavailable: ' + str(usage_failure)) from usage_failure
                if isinstance(decision, dict) and isinstance(decision.get('candidates'), list):
                    count = len(decision['candidates'])
                    if count and not self._store.reserve_budget(run_id, 'proposal_count', count):
                        outcome = 'exhausted'
                        break
                try:
                    validate_decision(decision)
                except PortError as exc:
                    raise PortError('provider_protocol', exc.message) from exc
                if decision['request_id'] != request_id:
                    raise PortError('provider_protocol', 'Decision request ID mismatch')
                check_deadline()
                self._store.record_control(run_id, 'decision_recorded',
                    {'request_id': request_id, 'decision': cast(JsonValue, deepcopy(decision))})
                if decision['status'] == 'error':
                    assert decision['error'] is not None
                    raise PortError(decision['error']['code'], decision['error']['message'])
                if decision['status'] == 'stop':
                    outcome = 'failed'
                    break
                selected = next((c for c in decision['candidates']
                                 if all(a['op'] in task['allowed_ops'] for a in c['actions'])), None)
                if selected is None:
                    continue
                command: Command = dict(schema_version='1.0.0', run_id=run_id,
                    command_id=f'command-{request_id}', branch_id=branch_id,
                    expected_revision=observation['revision'],
                    action=cast(dict[str, JsonValue], deepcopy(selected['actions'][0])))
                receipt = self._store.execute(command, self._runtime)
                observation = deepcopy(receipt['after'])
                if receipt['disposition'] == 'rejected':
                    assert receipt['error'] is not None
                    if receipt['error']['code'] == 'state_conflict':
                        continue
                    raise PortError(receipt['error']['code'], receipt['error']['message'])
                transition: TransitionResult = dict(before=deepcopy(receipt['before']['state']),
                    after=deepcopy(receipt['after']['state']),
                    accepted=receipt['disposition'] == 'applied', error=deepcopy(receipt['error']))
                audit = self._verifier.audit_transition(command['action'], task['allowed_ops'], transition)
                verification = self._verifier.check(deepcopy(task), deepcopy(observation['state']))
                if not audit['valid']:
                    outcome = 'audit_failed'
                    break
                if verification['success']:
                    outcome = 'success'
                    break
        except KeyboardInterrupt:
            outcome = 'cancelled'
        except PortError as exc:
            if exc.code in ('storage_error', 'idempotency_conflict', 'run_closed', 'internal_error'):
                raise
            if exc.code == 'audit_failed':
                outcome = 'audit_failed'
            elif not verification['success'] and (exc.code == 'budget_exhausted' or monotonic() >= deadline):
                outcome = 'exhausted'
            else:
                outcome = 'success' if verification['success'] else 'provider_error'
        observation = self._store.observe(run_id, branch_id)
        verification = self._verifier.check(deepcopy(task), deepcopy(observation['state']))
        exported = self._store.export_run(run_id)
        usage_counts = self._store.usage(run_id)
        unknown = missing_usage > 0
        def total_optional(key: str) -> int | float | None:
            values = [u[key] for u in provider_usages]  # type: ignore[literal-required]
            return None if unknown or any(v is None for v in values) else sum(values)
        currencies = {u['cost_currency'] for u in provider_usages if u['cost_currency'] is not None}
        cost = total_optional('cost_amount') if len(currencies) <= 1 else None
        metrics: Metrics = dict(
            **usage_counts, applied_actions=sum(r['disposition'] == 'applied' for r in exported['receipts']),
            invalid_actions=sum(r['disposition'] == 'invalid' for r in exported['receipts']),
            cache_hits=0, provider_calls=sum(u['provider_calls'] for u in provider_usages) + missing_usage,
            input_tokens=cast(int | None, total_optional('input_tokens')),
            output_tokens=cast(int | None, total_optional('output_tokens')),
            wall_ms=(monotonic()-start)*1000, provider_ms=sum(u['provider_ms'] for u in provider_usages),
            cost_amount=cast(float | None, cost), cost_currency=next(iter(currencies), None) if len(currencies) <= 1 else None)
        provenance = deepcopy(self._provenance)
        provenance['seed'] = task['seed']
        provenance['config_digest'] = 'sha256:' + sha256(canonical_json(cast(JsonValue, config)).encode()).hexdigest()
        summary: RunSummary = dict(schema_version='1.0.0', run_id=run_id, task_id=task['task_id'],
            status=outcome, final_observation=deepcopy(observation),
            final_verification=deepcopy(verification), metrics=metrics, provenance=provenance)
        validate_object('RunSummary', summary)
        self._store.finish_run(run_id, summary)
        return deepcopy(summary)
