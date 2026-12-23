"""Index one session file: the row of a transcript, without a walk of its folder."""

from __future__ import annotations

from pathlib import Path


async def index_session_file(session_type: str, path: Path) -> str | None:
    """Index ONE worker session transcript (claude/codex/copilot) and return its
    entity id, or None when the file is not that type's asset. The type is named
    because session files share an extension and classify to nothing from a bare
    path; only this file is read, never its siblings."""
    from flow_sdk.fs_store.resolve import NotAnAsset, index_one, resolve_asset  # noqa: PLC0415

    try:
        resolved = await resolve_asset(path, write=False, type_name=session_type)
    except NotAnAsset:
        return None
    if resolved.owner is None:  # resolve_asset already looked the row up by path
        await index_one(resolved)
    return resolved.id
