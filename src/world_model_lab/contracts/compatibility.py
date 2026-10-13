from importlib.resources import files
import json
from typing import Any

from .ports import PortError


def check_compatibility(schema_version: str, env_version: str) -> None:
    compatibility: dict[str, Any] = json.loads(files(__package__).joinpath("compatibility.json").read_text(encoding="utf-8"))
    if {"schema_version": schema_version, "env_version": env_version} not in compatibility["supported"]:
        raise PortError("schema_mismatch", "Unsupported contract/environment version combination")


def contract_digest() -> str:
    digest: dict[str, str] = json.loads(files(__package__).joinpath("digest.json").read_text(encoding="utf-8"))
    return digest["contract_digest"]
