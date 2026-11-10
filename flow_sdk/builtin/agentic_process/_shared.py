"""Shared time helpers for agentic process/processor."""

from __future__ import annotations

from datetime import datetime, timezone


def _now_iso(timespec: str = "auto") -> str:
    return datetime.now(timezone.utc).isoformat(timespec=timespec).replace("+00:00", "Z")
