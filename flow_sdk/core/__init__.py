"""Core module exports, each loaded when first asked for. The entity model brings the whole database and web layer:
the browser server of every session, which needs one small module of this package, held 40 MB of it for nothing."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flow_sdk.actions.action_registry import action
    from flow_sdk.core.entity.entity_model import Entity
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp

__all__ = ["Entity", "QueryFilter", "QueryOp", "ExpressionNode", "action"]

_LAZY = {
    "Entity": "flow_sdk.core.entity.entity_model",
    "QueryFilter": "flow_sdk.db.drivers.query",
    "QueryOp": "flow_sdk.db.drivers.query",
    "ExpressionNode": "flow_sdk.db.drivers.query",
    # The real ActionManager instance that registers actions
    "action": "flow_sdk.actions.action_registry",
}


def __getattr__(name: str):
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = globals()[name] = getattr(importlib.import_module(module), name)
    return value
