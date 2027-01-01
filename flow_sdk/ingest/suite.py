"""What the shared channel suites have in common: a case, the list of a suite's cases chosen by a channel's
``capabilities``, and one saved source reading its double. ``channel_suite`` is for messages, ``event_suite`` for
calendars."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable

from flow_sdk.sources.capabilities import CapabilitiesSpec


@dataclass
class Subject:
    """One saved, active source of the channel and the double it reads."""

    source: Any
    double: Any
    capabilities: CapabilitiesSpec

    def needs(self, protocol: type) -> Any:
        """The double, for a case that needs ``protocol`` of it."""
        assert isinstance(self.double, protocol), f"{self.double.provider}: its Double is not {protocol.__name__}"
        return self.double


@asynccontextmanager
async def saved(double: Any, **fields: Any) -> AsyncIterator[Any]:
    """An active source of the open double's channel; ``fields`` are the row's. Gone at the end."""
    from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415
    from flow_sdk.ingest.testing import make_data_source  # noqa: PLC0415

    source = make_data_source(
        double.provider, name=f"suite {double.provider} {uuid.uuid4().hex[:6]}", config=dict(double.config),
        status=SourceStatus.ACTIVE.value, **{**fields, **dict(double.fields)},
    )
    await source.save()
    try:
        yield source
    finally:
        await source.delete()


@asynccontextmanager
async def connected(double: Any, subject: type[Subject], **fields: Any) -> AsyncIterator[Any]:
    """``saved``, read once while there is nothing yet: what comes next is new, not a backfill."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.ingest.sync import sync_source  # noqa: PLC0415

    async with saved(double, **fields) as source:
        await sync_source(source)
        yield subject(source, double, DataDriver.loaded(double.provider).cls.capabilities)


@dataclass(frozen=True)
class Case:
    name: str
    #: Asked with the channel's ``capabilities``.
    applies: Callable[[Any], bool]
    run: Callable[[Any], Awaitable[None]]
    #: A stress case: wall-clock-bound, run in the long tier.
    stress: bool = False


class Cases(list[Case]):
    """A suite's cases. ``@CASES.case(applies)`` adds one."""

    def case(self, applies: Callable[[Any], bool], *, stress: bool = False) -> Callable:
        def register(fn: Callable[[Any], Awaitable[None]]) -> Callable[[Any], Awaitable[None]]:
            self.append(Case(fn.__name__, applies, fn, stress))
            return fn

        return register

    def chosen(self, capabilities: CapabilitiesSpec, *, stress: bool = False) -> list[Case]:
        return [c for c in self if c.stress == stress and c.applies(capabilities)]


__all__ = ["Case", "Cases", "Subject", "connected", "saved"]
