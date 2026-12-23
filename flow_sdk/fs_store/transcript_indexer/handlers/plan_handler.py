from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from flow_sdk.transcript_analyzer.entries.exit_plan_mode import ExitPlanModeEntry
from flow_sdk.transcript_analyzer.entry import EntryKind, TranscriptEntry

from ..handler import TranscriptContext

if TYPE_CHECKING:
    from flow_sdk.builtin.claude_memory_entities import ClaudePlan

logger = logging.getLogger(__name__)


async def resolve_plan(plan_file_path: str | Path | None) -> "ClaudePlan | None":
    """Resolve the ``ClaudePlan`` entity for a plan file path.

    Indexes that one file when it has no row yet (the streamer path writes the
    plan then immediately cross-links), and stamps no id into it: the file is
    Claude's. Returns ``None`` when the path is empty/absent, is no plan to the
    registry, or cannot be indexed. This is plan *resolution* — the
    cross-linking itself goes through the generic ``cross_link_entities``
    primitive at the call site.
    """
    if not plan_file_path:
        return None
    from flow_sdk.fs_store.resolve import NotAnAsset, ensure_entity, resolve_asset  # noqa: PLC0415

    try:
        resolved = await resolve_asset(plan_file_path, write=False, strict=True, placed_only=True)
        if resolved.type_name != "plan":
            return None
        return resolved.owner or await ensure_entity(resolved)
    except NotAnAsset:
        return None
    except Exception:  # noqa: BLE001 — one bad file must not end the caller's flush
        logger.warning("resolve_plan: %s could not be indexed", plan_file_path, exc_info=True)
        return None


class PlanHandler:
    """Cross-link ClaudePlan ↔ AgenticProcess via private_context_entities.

    Resolves the plan (on-demand index fallback via :func:`resolve_plan`) and
    the owning process (by ``session_id``), sets the AP's ``plan_path`` scalar
    when stale, and mutually links them through the generic
    ``cross_link_entities`` primitive.
    """

    match_kind: ClassVar[EntryKind | None] = EntryKind.TOOL_USE
    match_tool_name: ClassVar[str | None] = "ExitPlanMode"

    async def handle(self, entry: TranscriptEntry, ctx: TranscriptContext) -> None:
        if not isinstance(entry, ExitPlanModeEntry):
            return
        from flow_sdk.builtin.agentic_process import AgenticProcess
        from flow_sdk.core.entity.cross_link import cross_link_entities

        plan = await resolve_plan(entry.plan_file_path)
        if plan is None:
            return
        proc = await AgenticProcess.get_by_session_id(entry.session_id)
        if proc is None:
            return
        path_str = str(entry.plan_file_path)
        if proc.plan_path != path_str:
            proc.plan_path = path_str
            await proc.save()
        await cross_link_entities(plan, proc, b_data={"path": path_str})
