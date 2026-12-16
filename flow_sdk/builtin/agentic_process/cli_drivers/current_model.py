"""Read one worker's model on demand. Drivers supply all native format knowledge."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from flow_sdk.builtin.agentic_process.cli_drivers.session_paths import parse_iso_datetime
from flow_sdk.builtin.agentic_process.cli_drivers.transcript_tail_status import TAIL_BYTES, TAIL_MAX_BYTES
from flow_sdk.builtin.agentic_process.model_tiers import is_model_tier
from flow_sdk.preferences import NATIVE_MODEL

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess


def latest_model(
    path: Path | None,
    extract: Callable[[dict], str | None],
    *,
    process: AgenticProcess | None = None,
    full: bool = False,
) -> str | None:
    """Scan the exact session's tail, tolerating partial writes and oversized tool output."""
    if path is None:
        return None
    started = parse_iso_datetime(process._worker_started_at()) if process and process.pty_mode else None
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            for limit in (TAIL_BYTES, size if full else TAIL_MAX_BYTES):
                stream.seek(max(0, size - limit))
                for row in reversed(stream.read(min(size, limit)).splitlines()):
                    try:
                        event = json.loads(row)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    model = extract(event)
                    if not isinstance(model, str) or not model.strip():
                        continue
                    if started and (when := parse_iso_datetime(event.get("timestamp"))) and when < started:
                        continue
                    return model.strip()
                if size <= limit:
                    break
    except OSError:
        pass
    return None


async def observe_model(
    process: AgenticProcess, session: Callable[[], str | None], configured: Callable[[], str | None] | None = None,
) -> str | None:
    """Prefer live worker evidence over the launch binding and native configuration.

    cli_options() can adopt a session. Binding can migrate credentials and model maps.
    Neither is a read API. A pending edit to a running PTY is also not its launch model.
    """
    def read() -> str | None:
        if process.session_id and (model := session()):
            return model
        if process.resolved_model_slug:
            return process.resolved_model_slug
        snapshot = (process.last_started_snapshot or {}).get("worker") if process.pty_mode else None
        intent = (snapshot if snapshot is not None else process.cli_config or {}).get("model")
        if intent and intent != NATIVE_MODEL:
            # Native PTY resume can intentionally omit a previous launch choice.
            if snapshot is not None and process.session_id:
                return None
            return None if is_model_tier(intent) else intent
        return configured() if configured else None

    try:
        model = await asyncio.to_thread(read)
    except (OSError, ValueError):
        return None
    return model if isinstance(model, str) and model.strip() else None
