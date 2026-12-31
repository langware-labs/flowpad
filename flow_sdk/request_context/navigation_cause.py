"""Why the current task opens or moves tabs (``NavigationCause``), for code that is many calls away from
whoever asked. Tracking never blocks: what cannot be read is ``unknown``, and the tab still opens."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, TypeVar

from flow_sdk.request_context.calling_process import calling_process
from flow_sdk.schema.data_spec.navigation_cause_spec import NavigationCause
from flow_sdk.schema.data_spec.spec import DataSpec

Spec = TypeVar("Spec", bound=DataSpec)

_current: ContextVar[NavigationCause | None] = ContextVar("flowpad_navigation_cause", default=None)


def read_as(schema: type[Spec], raw: Any) -> Spec | None:
    """What a browser sent or a row stored; ``None`` when it is missing or this version cannot read it."""
    try:
        return schema.model_validate(raw) if raw else None
    except ValueError:
        return None


def current_cause(**otherwise: Any) -> NavigationCause:
    """The cause in force, else the calling session, else ``otherwise`` (the fields of one)."""
    if (active := _current.get()) is not None:
        return active
    if process := calling_process():
        otherwise = {**otherwise, "actor": "session", "source": f"agentic_process-{process}"}
    return NavigationCause(**otherwise)


@contextmanager
def caused_by(cause: Any = None, **otherwise: Any) -> Iterator[NavigationCause]:
    """Every tab opened inside has this one cause. Without a readable one, ``current_cause(**otherwise)``."""
    cause = read_as(NavigationCause, cause) or current_cause(**otherwise)
    token = _current.set(cause)
    try:
        yield cause
    finally:
        _current.reset(token)
