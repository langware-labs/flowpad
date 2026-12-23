"""TranscriptStreamer subscriber that bridges per-session deltas to the
matching :class:`AgenticProcess`.

This is the upper-layer adapter that ties the lower-layer streamer (no entity
knowledge) to AP-aware logic. Loaded during ``load_entities()`` (AP package
import time), so the subscriber is registered well before the first transcript scan
runs.

The dispatch contract:
    - Streamer calls every registered subscriber with
      ``(session_id, jsonl_path, new_entries)``.
    - We resolve the AgenticProcess by ``session_id``; if none exists, the
      file is from an unmanaged session (e.g. a transcript on disk with no
      paired AP) and we no-op.
    - The AP's :meth:`on_transcript_change` handles per-entry routing.
    - The return value says whether the session is claimed: True when an AP
      owns it, False otherwise. The registry's startup catch-up keeps a
      parsed streamer only for a claimed session.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter
from flow_sdk.transcript_streamer.registry import transcript_streamer_registry

if TYPE_CHECKING:
    from flow_sdk.transcript_analyzer.entry import TranscriptEntry

_log = logging.getLogger(__name__)


async def _route_to_ap(
    session_id: str,
    jsonl_path: Path,
    new_entries: list["TranscriptEntry"],
) -> bool:
    """Resolve the AP for this session_id and forward the delta to it.
    Returns True when at least one AP owns the session."""
    if not session_id:
        return False
    # Lazy import: AgenticProcess module loads this submodule at import time,
    # so a top-level import would cycle.
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.agentic_process import works_on_transcript

    try:
        aps = await AgenticProcess.local_owners_of_session(session_id)
    except Exception:
        _log.exception("transcript_subscriber: AP lookup failed for session %s", session_id)
        return False
    if not aps:
        aps = await _adopt_unstamped_session(session_id, jsonl_path, new_entries)
    if not aps:
        # Unmanaged session — transcript exists but no AP paired with it.
        return False
    streamer = transcript_streamer_registry.get_streamer_by_path(jsonl_path)
    if streamer is not None:
        owners = [str(ap.id) for ap in aps]
        streamer.working = lambda: any(works_on_transcript(owner) for owner in owners)
    # Dispatch to every matching AP (forked / shared sessions are rare but
    # real — same JSONL can back multiple AgenticProcess entities).
    for ap in aps:
        try:
            await ap.on_transcript_change(jsonl_path, new_entries)
        except Exception:
            _log.exception(
                "transcript_subscriber: on_transcript_change raised on AP %s", ap.id
            )
    return True


async def _adopt_unstamped_session(
    session_id: str, jsonl_path: Path, entries: list["TranscriptEntry"],
) -> list:
    """Pair a new transcript with the running process that launched it before its id was known.

    A harness that mints its session id after launch (codex, opencode) starts
    with no ``session_id``, so the lookup above cannot match its events. A
    transcript announces its identity once, in its ``session_meta`` header, so
    adoption runs only on the batch carrying it — once per file, not per write.
    Each id-less running process of that vendor resolves its own transcript
    through its driver; the one that owns this file adopts the id.
    """
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.session_status import LIVE_STATUSES
    from flow_sdk.db.drivers.query import QueryOp
    from flow_sdk.flowpad_types.vendors import vendor_for_path
    from flow_sdk.instance_settings import get_instance_settings

    if not any(getattr(entry, "meta_kind", None) == "session_meta" for entry in entries):
        return []
    vendor = vendor_for_path(jsonl_path, get_instance_settings().vendor_homes)
    if vendor is None:
        return []
    try:
        candidates = await AgenticProcess.local_rows(entities_filter=QueryFilter(match=ExpressionNode(
            op=QueryOp.AND, operands=[
                ExpressionNode(worker_type=vendor.worker_type),
                ExpressionNode(op=QueryOp.IN, operands=["status", list(LIVE_STATUSES)]),
            ],
        )))
    except Exception:
        _log.exception("transcript_subscriber: adoption lookup failed for session %s", session_id)
        return []
    for ap in candidates:
        if not ap.session_id and await ap.adopt_discovered_session() == session_id:
            return [ap]
    return []


# Register at module load. The AP package's __init__ imports this submodule
# so the subscriber is in place before a transcript scan dispatches anything.
transcript_streamer_registry.subscribe("agentic_process", _route_to_ap)
