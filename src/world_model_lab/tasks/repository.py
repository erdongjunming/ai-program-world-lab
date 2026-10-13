from copy import deepcopy
import hashlib
from pathlib import Path
from typing import cast

from world_model_lab.contracts import (
    JsonValue, PortError, Task, canonical_json, parse_json, validate_task,
)


class JsonTaskRepository:
    def __init__(self, root_dir: str) -> None:
        path = Path(root_dir)
        if path.is_dir():
            collections = sorted(path.glob("*.jsonl"))
            if len(collections) != 1:
                raise PortError("schema_mismatch", "Repository directory must contain exactly one JSONL collection")
            path = collections[0]
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as exc:
            raise PortError("storage_error", "Cannot read UTF-8 task collection") from exc
        if not lines or any(not line.strip() for line in lines):
            raise PortError("schema_mismatch", "Task collection must contain nonempty JSONL records")
        self._tasks: dict[str, Task] = {}
        canonical_lines: list[str] = []
        for line in lines:
            value = parse_json(line)
            task = cast(Task, value)
            validate_task(task)
            if task["task_id"] in self._tasks:
                raise PortError("schema_mismatch", "Duplicate task_id in collection")
            self._tasks[task["task_id"]] = deepcopy(task)
            canonical_lines.append(canonical_json(cast(JsonValue, task)))
        payload = ("\n".join(canonical_lines) + "\n").encode("utf-8")
        self._digest = "sha256:" + hashlib.sha256(payload).hexdigest()

    def load(self, task_id: str) -> Task:
        try:
            return deepcopy(self._tasks[task_id])
        except KeyError as exc:
            raise PortError("invalid_argument", f"Unknown task_id: {task_id}") from exc

    def list_ids(self) -> list[str]:
        return sorted(self._tasks)

    def dataset_digest(self) -> str:
        return self._digest
