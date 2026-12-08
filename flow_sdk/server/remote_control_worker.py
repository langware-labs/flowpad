"""This app's own connection to the hub for a Remote control node.

A machine set up from Remote control is a hub ComputeNode like one from ``flow connect``, and is connected the same
way: the ``user_machine`` worker dials the hub and serves the node. Here the APP runs that worker, inside the
server process -- the Remote control conversation writes the assistant's session and the Stream Inbox rows, and a second
writer beside a live server is lock contention (``core/headless_turn``).

One task at most. It starts at boot and right after Remote control setup registered the node, and only for a
locked node (``access_keys.is_locked_node``) with a hub key that still works. A credential the hub refuses ends
it with one log line; the next start of the app, or the next setup, tries again.
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

_task: asyncio.Task | None = None


def is_running() -> bool:
    return _task is not None and not _task.done()


def connection() -> dict | None:
    """What the worker needs to serve this machine's node -- ``{node_id, machine_id, api_base_url, api_key}`` --
    or None when there is nothing to serve: no locked node here, no hub, or no working hub key."""
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415
    from flow_sdk.cloud_client.client import ApiConfig  # noqa: PLC0415
    from flow_sdk.core.compute import access_keys, hub_node  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    state = access_keys.read_state()
    node_typeid = state["node_typeid"]
    if not access_keys.is_locked_node(state) or not node_typeid:
        return None
    api_base_url = ApiConfig.from_env().api_base_url
    api_key = resolve_hub_api_key(require_live=True) if api_base_url else None
    if not api_base_url or not api_key:
        return None
    return {
        "node_id": node_typeid.removeprefix(f"{EntityType.COMPUTE_NODE.value}-"),
        "machine_id": hub_node.machine_id(),
        "api_base_url": api_base_url,
        "api_key": api_key,
    }


async def _serve(found: dict) -> None:
    from flow_sdk.compute.user_machine import WorkerAuthRejected, run_worker  # noqa: PLC0415

    try:
        await run_worker(**found)
    except WorkerAuthRejected as e:
        logger.info("remote control: the hub refused this machine's connection, not retrying: %s", e)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 — never take the server down with it
        logger.warning("remote control: the machine's hub connection ended: %s", e)


def start_if_needed() -> bool:
    """Start the worker when this machine has a Remote control node to serve and none is running. Answers whether
    one is running after the call. Needs a running loop."""
    global _task  # noqa: PLW0603
    if is_running():
        return True
    found = connection()
    if found is None:
        return False
    _task = asyncio.get_running_loop().create_task(_serve(found), name="remote-control-worker")
    logger.info("remote control: serving node %s to the hub", found["node_id"])
    return True


async def stop() -> None:
    global _task  # noqa: PLW0603
    task, _task = _task, None
    if task is None or task.done():
        return
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass
