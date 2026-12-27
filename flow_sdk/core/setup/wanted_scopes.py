"""Which scopes ONE use point asks for beyond its connection's own set, and through which scope group.

A connection's own scopes are what every connect of it consents to. Some permissions are needed only by
some uses: writing back to Drive needs full ``drive`` where reading needs ``drive.readonly``. A connect
asks for exactly what the data source it was started from needs — it writes back (not ``read_only``), or
its store keeps a dataset's rows — and nothing another source needs. A local provider bounds the extra by
its ``optional_scopes``; a hub provider's own manifest bounds it on the hub.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


async def use_point(provider: str, source_id: str) -> tuple[str, list[str]]:
    """``(scope group, extra scopes)`` of the data source a connect is for — one read of the source."""
    from flow_sdk.builtin.source_requirements import source_sign_in  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import get_local_provider  # noqa: PLC0415

    source = await _source(source_id)
    need = await source_sign_in(source) if source is not None else None
    asked = (provider or "").strip().lower()
    if need is None or (asked and need.name.lower() != asked):
        return "", []
    wanted = set(need.scopes)
    local = get_local_provider(asked)
    # For providers with no local scope list the hub alone bounds consent.
    if local is not None and (local.scopes or local.optional_scopes):
        wanted &= set(local.optional_scopes)
        wanted -= set(local.scopes)
    return need.group, sorted(wanted)


async def scopes_for_source(provider: str, source_id: str) -> list[str]:
    """The scopes beyond ``provider``'s own set that the data source ``source_id`` needs, sorted.
    ``[]`` for no source or an unknown one; a read-only source gets its reading scopes only."""
    return (await use_point(provider, source_id))[1]


async def group_for_source(source_id: str) -> str:
    """The connector scope group the data source ``source_id`` reads through (its driver's ``auth.group``)."""
    return (await use_point("", source_id))[0]


async def _source(source_id: str):
    if not source_id:
        return None
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    try:
        return await DataSource.get_by_id(source_id)
    except Exception:  # noqa: BLE001 — a connect never fails because this could not be asked
        logger.warning("[oauth] could not read source %s for its scopes", source_id, exc_info=True)
        return None


__all__ = ["group_for_source", "scopes_for_source", "use_point"]
