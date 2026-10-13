from collections import Counter, deque
from copy import deepcopy
import hashlib
from pathlib import Path
import random
from typing import Literal, cast

from world_model_lab.contracts import (
    Action, JsonValue, Operation, PortError, RuntimePort, State, Task,
    VerifierPort, canonical_json, validate_task,
)


Family = Literal["set", "add", "copy", "swap", "combined", "restricted"]


def _generation_actions() -> list[Action]:
    """Enumerate legal generation inputs without depending on a planner."""
    actions: list[Action] = []
    actions.extend({'op': 'SET', 'index': i, 'value': v} for i in range(4) for v in range(-8, 9))
    actions.extend({'op': 'ADD', 'index': i, 'delta': d} for i in range(4) for d in range(-2, 3))
    actions.extend({'op': 'COPY', 'source': i, 'target': j} for i in range(4) for j in range(4))
    actions.extend({'op': 'SWAP', 'left': i, 'right': j} for i in range(4) for j in range(4))
    return actions
_COUNTS: dict[str, dict[Family, int]] = {
    "smoke": {"set": 5, "add": 5, "copy": 5, "swap": 5, "combined": 5, "restricted": 5},
    "dev": {"set": 15, "add": 20, "copy": 15, "swap": 15, "combined": 15, "restricted": 20},
}


def _digest(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _json(value: object) -> str:
    return canonical_json(cast(JsonValue, value))


def _fingerprint(task: Task) -> str:
    return _json({name: task[name] for name in ("initial", "goal", "allowed_ops")})


def _task(task_id: str, family: Family, initial: State, final: State, operations: list[Operation]) -> Task:
    changed = [index for index in range(4) if initial["registers"][index] != final["registers"][index]]
    return {
        "schema_version": "1.0.0", "task_id": task_id, "family": family,
        "initial": deepcopy(initial),
        "goal": {"targets": [{"index": index, "value": final["registers"][index]} for index in changed], "preserve": [index for index in range(4) if index not in changed]},
        "allowed_ops": list(operations), "max_attempts": 20, "max_decisions": 20,
        "max_proposals": 40, "max_plan_evaluations": 5000, "seed": 42,
    }


class FrozenTaskGenerator:
    def __init__(self, runtime: RuntimePort, verifier: VerifierPort) -> None:
        self._runtime = runtime
        self._verifier = verifier

    def _execute(self, state: State, actions: list[Action], allowed_ops: list[Operation]) -> tuple[State, list[State]]:
        current, states = deepcopy(state), []
        for action in actions:
            result = self._runtime.transition(deepcopy(current), deepcopy(action), list(allowed_ops))
            if not result["accepted"] or not self._verifier.audit_transition(action, allowed_ops, result)["valid"]:
                raise PortError("audit_failed", "Generator Runtime produced an invalid transition")
            current = deepcopy(result["after"])
            states.append(deepcopy(current))
        return current, states

    def _candidate(self, dataset: str, family: Family, number: int, rng: random.Random) -> tuple[Task, list[Action]]:
        initial: State = {"env_version": "reg4/1.0.0", "registers": [rng.randint(-4, 4) for _ in range(4)]}
        index = rng.randrange(4)
        actions: list[Action]
        allowed_ops: list[Operation]
        if family == "set":
            allowed_ops = ["SET"]
            actions = [{"op": "SET", "index": index, "value": rng.randint(-8, 8)}]
        elif family == "add":
            allowed_ops = ["ADD"]
            actions = [{"op": "ADD", "index": index, "delta": rng.choice([-2, -1, 1, 2])} for _ in range(rng.randint(1, 4))]
        elif family == "copy":
            allowed_ops = ["COPY"]
            target = rng.choice([target for target in range(4) if target != index])
            actions = [{"op": "COPY", "source": index, "target": target}]
        elif family == "swap":
            allowed_ops = ["SWAP"]
            right = rng.choice([right for right in range(4) if right != index])
            actions = [{"op": "SWAP", "left": index, "right": right}]
        else:
            allowed_ops = ["SET", "ADD", "COPY", "SWAP"]
            choices = _generation_actions()
            actions = [deepcopy(rng.choice(choices)) for _ in range(rng.randint(3, 6))]
            if len({action["op"] for action in actions}) < 2:
                actions.append({"op": "ADD", "index": index, "delta": 1})
        final, _ = self._execute(initial, actions, allowed_ops)
        return _task(f"{dataset}-{family}-{number:03d}", family, initial, final, allowed_ops), actions

    def _restricted(self, dataset: str, number: int, index: int, value: int) -> tuple[Task, list[Action], int]:
        initial: State = {"env_version": "reg4/1.0.0", "registers": [0, 0, 0, 0]}
        sign = 1 if value > 0 else -1
        actions: list[Action] = [{"op": "ADD", "index": index, "delta": sign * 2} for _ in range(abs(value) // 2)]
        if abs(value) % 2:
            actions.append({"op": "ADD", "index": index, "delta": sign})
        final, _ = self._execute(initial, actions, ["ADD"])
        task = _task(f"{dataset}-restricted-{number:03d}", "restricted", initial, final, ["ADD"])
        shortest = self._restricted_shortest(initial, index, value)
        if shortest != (abs(value) + 1) // 2:
            raise PortError("audit_failed", "Restricted bounded search and numeric lower bound disagree")
        return task, actions, shortest

    def _restricted_shortest(self, initial: State, index: int, target: int) -> int:
        # ADD cannot transfer values across registers; this projection is exhaustive for the target coordinate.
        queue = deque([(deepcopy(initial), 0)])
        seen = {0}
        while queue:
            state, depth = queue.popleft()
            if depth == 4:
                continue
            for delta in range(-2, 3):
                action: Action = {"op": "ADD", "index": index, "delta": delta}
                after, _ = self._execute(state, [action], ["ADD"])
                value = after["registers"][index]
                if value == target:
                    return depth + 1
                if value not in seen:
                    seen.add(value)
                    queue.append((after, depth + 1))
        raise PortError("audit_failed", "Restricted task was not reachable within four steps")

    def generate(self, output_dir: str, *, generator_commit: str) -> dict[str, JsonValue]:
        rng = random.Random(42)
        seen: set[str] = set()
        ids: set[str] = set()
        datasets: dict[str, list[Task]] = {"smoke": [], "dev": []}
        private: list[dict[str, JsonValue]] = []
        restricted_candidates = [(index, value) for index in range(4) for value in (-8, -7, -6, -5, 5, 6, 7, 8)]
        restricted_groups = {"dev": restricted_candidates[:20], "smoke": restricted_candidates[20:25]}
        attempts = 0

        def accept(dataset: str, task: Task, actions: list[Action], shortest: int | None = None) -> bool:
            fingerprint = _fingerprint(task)
            if fingerprint in seen:
                return False
            if task["task_id"] in ids:
                raise PortError("schema_mismatch", "Generator produced duplicate task_id")
            validate_task(task)
            final, states = self._execute(task["initial"], actions, task["allowed_ops"])
            if not 0 < len(actions) <= 20 or not self._verifier.check(task, final)["success"]:
                raise PortError("audit_failed", "Generation trajectory failed independent goal verification")
            if self._verifier.check(task, task["initial"])["success"]:
                return False
            seen.add(fingerprint)
            ids.add(task["task_id"])
            datasets[dataset].append(deepcopy(task))
            private.append({"dataset_id": f"{dataset}-v1-seed42", "task_id": task["task_id"], "actions": cast(JsonValue, deepcopy(actions)), "states": cast(JsonValue, deepcopy(states)), "shortest_steps": shortest, "proof": "ADD coordinate lower bound and projected bounded BFS" if shortest is not None else "Reachable generation trajectory; shortest path not claimed"})
            return True

        demo_initial: State = {"env_version": "reg4/1.0.0", "registers": [1, 2, 3, 4]}
        demo_action: Action = {"op": "SWAP", "left": 0, "right": 1}
        demo_final, _ = self._execute(demo_initial, [demo_action], ["SWAP"])
        accept("smoke", _task("swap-demo-001", "swap", demo_initial, demo_final, ["SWAP"]), [demo_action])
        for dataset, counts in _COUNTS.items():
            for family, count in counts.items():
                if family == "restricted":
                    for number, (index, value) in enumerate(restricted_groups[dataset], 1):
                        task, actions, shortest = self._restricted(dataset, number, index, value)
                        if not accept(dataset, task, actions, shortest):
                            raise PortError("schema_mismatch", "Duplicate restricted task content")
                    continue
                present = sum(task["family"] == family for task in datasets[dataset])
                while present < count:
                    if attempts >= 10_000:
                        raise PortError("budget_exhausted", "Could not fill frozen task collections in 10000 candidate attempts")
                    attempts += 1
                    task, actions = self._candidate(dataset, family, present + 1, rng)
                    if accept(dataset, task, actions):
                        present += 1

        files: dict[str, bytes] = {}
        collections: dict[str, JsonValue] = {}
        for dataset, tasks in datasets.items():
            tasks.sort(key=lambda task: task["task_id"])
            path = f"public/{dataset}.jsonl"
            payload = ("\n".join(_json(task) for task in tasks) + "\n").encode("utf-8")
            files[path] = payload
            collections[dataset] = {"dataset_id": f"{dataset}-v1-seed42", "path": path, "count": len(tasks), "digest": _digest(payload), "family_counts": cast(JsonValue, dict(Counter(task["family"] for task in tasks)))}
        private.sort(key=lambda record: cast(str, record["task_id"]))
        files["private/generation.jsonl"] = ("\n".join(_json(record) for record in private) + "\n").encode("utf-8")
        manifest: dict[str, JsonValue] = {
            "schema_version": "1.0.0", "env_version": "reg4/1.0.0", "seed": 42,
            "generator_commit": generator_commit,
            "generator_source_digest": _digest(Path(__file__).read_bytes()),
            "candidate_attempts": attempts, "collections": collections,
            "private_generation_digest": _digest(files["private/generation.jsonl"]),
            "difficulty": {"set": "single direct assignment", "add": "single-register bounded movement", "copy": "single directional copy", "swap": "single swap preserving other registers", "combined": "mixed generation trajectory with unrestricted SET; pipeline test", "restricted": "ADD-only coordinate target, proven minimum three or four actions"},
            "boundary": "Trusted script file separation; not a security sandbox for malicious Python",
        }
        files["manifest.json"] = (_json(manifest) + "\n").encode("utf-8")
        root = Path(output_dir)
        for relative, payload in files.items():
            existing = root / relative
            if existing.exists() and existing.read_bytes() != payload:
                raise PortError("storage_error", f"Refusing to overwrite frozen artifact: {relative}")
        for relative, payload in files.items():
            destination = root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                destination.write_bytes(payload)
        return deepcopy(manifest)
