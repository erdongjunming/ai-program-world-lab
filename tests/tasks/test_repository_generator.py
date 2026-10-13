from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from world_model_lab.contracts import PortError, canonical_json, validate_task
from world_model_lab.env import RegisterRuntime
from world_model_lab.tasks import FrozenTaskGenerator, JsonTaskRepository
from world_model_lab.verification import IndependentVerifier


GOLDEN = json.loads(Path("contracts/v1/golden.json").read_text(encoding="utf-8"))


def test_shipped_frozen_tasks_match_current_generator(tmp_path):
    manifest = json.loads(Path('tasks/manifest.json').read_text(encoding='utf-8'))
    FrozenTaskGenerator(RegisterRuntime(), IndependentVerifier()).generate(
        str(tmp_path), generator_commit=manifest['generator_commit'])
    for relative in ('public/smoke.jsonl', 'public/dev.jsonl', 'private/generation.jsonl', 'manifest.json'):
        assert Path('tasks', relative).read_bytes() == (tmp_path / relative).read_bytes(), relative


def test_repository_is_a_validated_single_collection_and_load_returns_copy(tmp_path):
    payload = canonical_json(GOLDEN["task"]) + "\n"
    (tmp_path / "only.jsonl").write_text(payload, encoding="utf-8")
    repository = JsonTaskRepository(str(tmp_path))
    assert repository.list_ids() == ["swap-demo-001"]
    first = repository.load("swap-demo-001")
    first["initial"]["registers"][0] = 8
    assert repository.load("swap-demo-001")["initial"]["registers"][0] == 1
    assert repository.dataset_digest() == "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
    (tmp_path / "another.jsonl").write_text(payload, encoding="utf-8")
    with pytest.raises(PortError):
        JsonTaskRepository(str(tmp_path))


@pytest.mark.parametrize("change", ["answer", "duplicate_id", "conflict"])
def test_repository_rejects_bad_or_leaking_tasks(tmp_path, change):
    task = deepcopy(GOLDEN["task"])
    if change == "answer":
        task["answer"] = [{"op": "SWAP", "left": 0, "right": 1}]
    if change == "conflict":
        task["goal"]["preserve"].append(0)
    line = canonical_json(task) + "\n"
    (tmp_path / "bad.jsonl").write_text(line * (2 if change == "duplicate_id" else 1), encoding="utf-8")
    with pytest.raises(PortError):
        JsonTaskRepository(str(tmp_path / "bad.jsonl"))


def fingerprint(task):
    return canonical_json({name: task[name] for name in ("initial", "goal", "allowed_ops")})


def test_frozen_generator_counts_reachability_restricted_difficulty_and_bytes(tmp_path):
    generator = FrozenTaskGenerator(RegisterRuntime(), IndependentVerifier())
    first = tmp_path / "first"
    second = tmp_path / "second"
    generator.generate(str(first), generator_commit="a" * 40)
    generator.generate(str(second), generator_commit="a" * 40)
    public_tasks = []
    for name, expected_counts in [("smoke", {"set": 5, "add": 5, "copy": 5, "swap": 5, "combined": 5, "restricted": 5}), ("dev", {"set": 15, "add": 20, "copy": 15, "swap": 15, "combined": 15, "restricted": 20})]:
        path = first / "public" / f"{name}.jsonl"
        assert path.read_bytes() == (second / "public" / f"{name}.jsonl").read_bytes()
        repository = JsonTaskRepository(str(path))
        tasks = [repository.load(task_id) for task_id in repository.list_ids()]
        assert Counter(task["family"] for task in tasks) == expected_counts
        assert all(set(task) == set(GOLDEN["task"]) for task in tasks)
        public_tasks.extend(tasks)
    assert len({task["task_id"] for task in public_tasks}) == 130
    assert len({fingerprint(task) for task in public_tasks}) == 130
    assert "swap-demo-001" in JsonTaskRepository(str(first / "public" / "smoke.jsonl")).list_ids()
    private = [json.loads(line) for line in (first / "private" / "generation.jsonl").read_text(encoding="utf-8").splitlines()]
    by_id = {item["task_id"]: item for item in private}
    runtime, verifier = RegisterRuntime(), IndependentVerifier()
    for task in public_tasks:
        validate_task(task)
        state = deepcopy(task["initial"])
        info = by_id[task["task_id"]]
        assert 0 < len(info["actions"]) <= 20
        for action in info["actions"]:
            result = runtime.transition(state, action, task["allowed_ops"])
            assert verifier.audit_transition(action, task["allowed_ops"], result)["valid"]
            state = result["after"]
        assert verifier.check(task, state)["success"]
        if task["family"] == "restricted":
            assert task["initial"]["registers"] == [0, 0, 0, 0]
            assert task["allowed_ops"] == ["ADD"]
            target = task["goal"]["targets"][0]
            assert abs(target["value"]) in (5, 6, 7, 8)
            assert info["shortest_steps"] == (abs(target["value"]) + 1) // 2
    assert (first / "manifest.json").read_bytes() == (second / "manifest.json").read_bytes()
    before = (first / "public" / "smoke.jsonl").read_bytes()
    generator.generate(str(first), generator_commit="a" * 40)
    assert (first / "public" / "smoke.jsonl").read_bytes() == before
    (first / "public" / "smoke.jsonl").write_bytes(b"already frozen different collection\n")
    with pytest.raises(PortError, match="frozen"):
        generator.generate(str(first), generator_commit="a" * 40)
