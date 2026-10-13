from collections.abc import Callable
from copy import deepcopy

from world_model_lab.contracts import (
    Action, Operation, PortError, Prediction, RuntimePort, State, StorePort,
    TransitionResult, WorldModelPort,
)


class MeteredRuntime:
    def __init__(self, runtime: RuntimePort, store: StorePort, run_id: str,
                 check_deadline: Callable[[], None]) -> None:
        self._runtime = runtime
        self._store = store
        self._run_id = run_id
        self._check_deadline = check_deadline

    def transition(self, state: State, action: object,
                   allowed_ops: list[Operation]) -> TransitionResult:
        self._check_deadline()
        if not self._store.reserve_budget(self._run_id, 'exact_queries', 1):
            raise PortError('budget_exhausted', 'Planning query budget exhausted')
        result = self._runtime.transition(deepcopy(state), deepcopy(action), list(allowed_ops))
        self._check_deadline()
        return deepcopy(result)


class MeteredWorldModel:
    def __init__(self, model: WorldModelPort, store: StorePort, run_id: str,
                 check_deadline: Callable[[], None]) -> None:
        self._model = model
        self._store = store
        self._run_id = run_id
        self._check_deadline = check_deadline

    def predict(self, state: State, action: Action) -> Prediction:
        self._check_deadline()
        if not self._store.reserve_budget(self._run_id, 'model_queries', 1):
            raise PortError('budget_exhausted', 'Planning query budget exhausted')
        result = self._model.predict(deepcopy(state), deepcopy(action))
        self._check_deadline()
        return deepcopy(result)
