from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import (
        CapabilityCheck,
        CapabilityKind,
        CapabilityResult,
        CapabilityScope,
        CapabilitySpec,
        CapabilityState,
        capability_kind_matches,
    )
    from .registry import (
        CapabilityRegistry,
        get_capability_registry,
        get_default_capability_specs,
    )
    from .summary import (
        CapabilitiesSummary,
        CapabilityAccess,
        CapabilityIntent,
        compute_capabilities_summary,
    )

# Lazy re-exports (PEP 562) keep ``import flow_sdk.core.capabilities.env_probe``
# stdlib-light without eagerly importing ``registry``, ``core.entity``, or ``fastapi``.
_LAZY_EXPORTS: dict[str, str] = {
    "CapabilityCheck": ".models",
    "CapabilityKind": ".models",
    "CapabilityResult": ".models",
    "CapabilityScope": ".models",
    "CapabilitySpec": ".models",
    "CapabilityState": ".models",
    "capability_kind_matches": ".models",
    "CapabilityRegistry": ".registry",
    "get_capability_registry": ".registry",
    "get_default_capability_specs": ".registry",
    "CapabilitiesSummary": ".summary",
    "CapabilityAccess": ".summary",
    "CapabilityIntent": ".summary",
    "compute_capabilities_summary": ".summary",
}


def __getattr__(name: str):
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(mod_name, __name__), name)
    globals()[name] = value
    return value


async def capability_available(kind: str) -> bool | None:
    """Tri-state readiness: True = available, False = not available,
    None = unknown (never tried, or the last probe errored — both retryable
    via :func:`setup_capability`). Reads the persisted row state; does NOT
    probe."""
    from flow_sdk.builtin.capability import Capability

    from .models import CapabilityState

    row = await Capability.get_by_kind(kind)
    state = row.state if row else CapabilityState.NONE.value
    if state == CapabilityState.AVAILABLE:
        return True
    if state == CapabilityState.NOT_AVAILABLE:
        return False
    return None


async def setup_capability(kind: str) -> bool:
    """Run the capability's setup (the registry ``install`` verb) to a
    terminal verdict: True ⇔ available afterwards.

    Thin orchestration over existing machinery: install spawns the headless
    agentic install process; its monitor re-runs discovery and persists the
    post-install state, so we await the monitor's verdict and re-read."""
    import asyncio

    from flow_sdk.core.capabilities.registry import _INSTALL_MONITOR_TASKS, get_capability_registry

    check = await get_capability_registry().setup(kind)
    if check.result.process_id:
        # The install monitor task awaits the process, re-discovers, and
        # persists the terminal state — wait for the monitors to drain.
        monitors = [t for t in _INSTALL_MONITOR_TASKS if not t.done()]
        if monitors:
            await asyncio.wait(monitors)
    return (await capability_available(kind)) is True


__all__ = [
    "CapabilitiesSummary",
    "CapabilityAccess",
    "CapabilityCheck",
    "CapabilityIntent",
    "CapabilityKind",
    "CapabilityRegistry",
    "CapabilitySpec",
    "CapabilityResult",
    "CapabilityState",
    "CapabilityScope",
    "capability_kind_matches",
    "capability_available",
    "compute_capabilities_summary",
    "get_capability_registry",
    "get_default_capability_specs",
    "setup_capability",
]
