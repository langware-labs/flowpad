"""Shared utilities. Each name loads its own module on first use (PEP 562): importing ``flow_sdk.utils`` -- which
any ``flow_sdk.utils.<x>`` import does -- used to pull FastAPI, httpx and every other utility in, about 8 s of a
CLI start on a slow Windows box, for a command that needed one environment helper."""

from importlib import import_module
from typing import Any

_WHERE = {
    "CommandExecutor": "command_executor",
    "read_files_in_parallel": "concurrency",
    "recommended_concurrency_limit": "concurrency",
    "get_bool_env_var": "environment",
    "ROOT_FOLDER": "file_system",
    "file_hash": "hashing",
    "iso_to_datetime": "serialization",
    "starlett_query_brackets_to_dict": "serialization",
    "type_safe_json": "serialization",
    "type_safe_json_dumps": "serialization",
    "sync_count_tokens": "text",
}


def __getattr__(name: str) -> Any:
    module = _WHERE.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


__all__ = [
    # Command execution
    "CommandExecutor",
    # Concurrency
    "read_files_in_parallel",
    "recommended_concurrency_limit",
    # Environment
    "get_bool_env_var",
    # File system
    "ROOT_FOLDER",
    # Hashing
    "file_hash",
    # Serialization
    "iso_to_datetime",
    "starlett_query_brackets_to_dict",
    "type_safe_json",
    "type_safe_json_dumps",
    # Text
    "sync_count_tokens",
]
