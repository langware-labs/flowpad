"""Severity tiers — the Python side of ``ts_sdk/src/models/severity.ts``."""

from __future__ import annotations

from enum import Enum


class SeverityTier(str, Enum):
    """Three-tier severity model — see ``severity.ts`` for UI rules."""

    ATTENTION = "attention"
    NOTABLE = "notable"
    INFO = "info"


SEVERITY_RANK: dict[SeverityTier, int] = {
    SeverityTier.ATTENTION: 2,
    SeverityTier.NOTABLE: 1,
    SeverityTier.INFO: 0,
}

