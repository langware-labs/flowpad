"""WebSocket router for minihub.

Handles WebSocket connections and message routing following the original FlowPad pattern.
"""

import asyncio
import contextvars
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Dict, Optional
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from flow_sdk import toplog
from flow_sdk.core.network.connection_manager import set_external_connection_lookup
from flow_sdk.core.network.connections import (
    add_connection as add_registry_connection,
)
from flow_sdk.core.network.connections import is_client_gone as _is_client_gone
from flow_sdk.core.network.connections import (
    remove_connection as remove_registry_connection,
)

from .ws_rest import forget_keystroke_nodes, handle_rest_message

websocket_router = APIRouter()


@dataclass
class ConnectionInfo:
    """Per-connection state: socket plus tab presence (visible/focused) and
    the monotonic timestamp of the last presence update, used to tie-break
    when selecting a single 'active' tab.

    ``browser_context`` mirrors the UI's per-tab data-context (current
    project / process / workspace TypeIds, etc). The UI sends a
    ``browser_context`` WS message on every change; agents read it via
    ``flow context list`` to drive "navigate to current X" style actions
    without asking the user for the id.
    """

    ws: WebSocket
    #: Whether this connection has identified itself as a browser TAB, by sending one of the
    #: two messages only the UI sends (``presence`` / ``browser_context``). Everything that
    #: targets "the tab the user is looking at" filters on this.
    #:
    #: It exists because a socket is not a tab. The CLI opens one to WAIT for backend frames,
    #: and with ``visible``/``focused`` defaulting to true it instantly outranked every real
    #: window: ``flow llm set auto`` connected, asked "is a tab open, send it to the chooser",
    #: was handed ITS OWN socket, reported "Opened the LLM setup in Flowpad" and then blocked
    #: forever on a window that had never been created.
    #:
    #: Safe to require: `use-presence-reporter.ts` sends `presence` forcibly from its `on_open`
    #: handler, so a real tab sets this within a round-trip of connecting.
    is_tab: bool = False
    #: Whether the app itself runs in this tab, so a show sent to it is answered (``ui_command_result``). Only
    #: ``presence`` says so: the SDK alone (a script, a jsdom test) also sends ``browser_context`` and answers nothing.
    confirms_shows: bool = False
    visible: bool = True
    focused: bool = True
    last_presence_at: float = field(default_factory=time.monotonic)
    browser_context: dict = field(default_factory=dict)
    #: Whether `app.tab.ready` was already emitted for this connection — its first
    #: `browser_context` frame is the moment; every later one is just a navigation.
    tab_ready_announced: bool = False


# Store active connections (id -> ConnectionInfo).
_active_connections: Dict[str, ConnectionInfo] = {}


class MinihubConnectionHandler:
    """Wrapper to make minihub WebSocket connections compatible with SDK's ConnectionHandler interface."""

    def __init__(self, websocket: WebSocket):
        self.websocket = websocket

    async def send_message(self, message):
        import json

        if isinstance(message, dict):
            message = json.dumps(message)
        await self.websocket.send_text(message)


def _minihub_connection_lookup(connection_id: str):
    """Lookup a connection by ID and return a ConnectionHandler-compatible wrapper."""
    info = _active_connections.get(connection_id)
    if info:
        return MinihubConnectionHandler(info.ws)
    return None


# Register minihub's connection lookup with the SDK
set_external_connection_lookup(_minihub_connection_lookup)

logger = logging.getLogger(__name__)


def get_active_connections() -> Dict[str, WebSocket]:
    """Get dict of all active connections (id -> WebSocket).

    Returns a fresh dict so callers can iterate without worrying about
    mutation during connect/disconnect. The underlying state lives in
    `_active_connections` as `ConnectionInfo` records.
    """
    return {cid: info.ws for cid, info in _active_connections.items()}


def get_connection_infos() -> Dict[str, ConnectionInfo]:
    """Return the live connection-info map (including visibility/focus state).

    Returns the live dict, not a copy — intended for internal server code
    that needs presence state. External callers should prefer
    ``get_active_connections()``.
    """
    return _active_connections


def on_screen(*ids: str) -> bool:
    """A window shows one of these entities: its address, or an entity it reports, names it."""
    shown = json.dumps([info.browser_context for info in list(_active_connections.values())])
    return any(each in shown for each in ids)


def get_active_connection_info() -> Optional[tuple[str, "ConnectionInfo"]]:
    """The 'active' connection with its full ``ConnectionInfo`` (presence +
    browser_context). This is where the selection rule lives; see
    ``get_active_connection`` for the socket-only form and the rule itself.
    """
    if not _active_connections:
        return None
    items = list(_active_connections.items())

    def _rank(kv):
        _cid, info = kv
        return (info.last_presence_at, _cid)

    # Tabs only. A non-UI socket (the CLI's event listener) is not somewhere a user can be
    # shown anything, and treating one as the active tab silently sends a navigation nowhere.
    items = [kv for kv in items if kv[1].is_tab]
    if not items:
        return None
    visible_focused = [kv for kv in items if kv[1].visible and kv[1].focused]
    if visible_focused:
        return max(visible_focused, key=_rank)
    visible = [kv for kv in items if kv[1].visible]
    if visible:
        return max(visible, key=_rank)
    return max(items, key=_rank)


def get_request_connection_info() -> Optional["ConnectionInfo"]:
    """The tab the current request came from: the one it names (``X-Flow-Connection-Id`` over
    HTTP, ``carries_initiator`` over WS), else the active tab. "The active tab" is only a guess --
    with two windows open it is the other one."""
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

    request_info = get_current_request_info()
    named = _active_connections.get(request_info.initiator_connection_id) if request_info else None
    if named is not None:
        return named
    active = get_active_connection_info()
    return active[1] if active else None


def get_active_connection() -> Optional[tuple[str, WebSocket]]:
    """Resolve the single 'active' connection used for agent-directed actions.

    Resolution order (first match wins):
      1. Connections where both ``visible`` and ``focused`` are true,
         newest ``last_presence_at``.
      2. Connections where ``visible`` is true, newest ``last_presence_at``.
      3. Any connection, newest ``last_presence_at``.
    Ties on ``last_presence_at`` are broken by ``connection_id`` (lexicographic).
    Returns ``None`` only when no connections are open.

    Same selection as ``get_active_connection_info``; this drops the
    ``ConnectionInfo`` and hands back the socket.
    """
    selected = get_active_connection_info()
    if selected is None:
        return None
    cid, info = selected
    return cid, info.ws


async def send_personal_message(message: str, websocket: WebSocket):
    """Send a message to a specific WebSocket connection."""
    try:
        await websocket.send_text(message)
    except Exception as e:
        if _is_client_gone(e):
            logger.debug(f"send_personal_message: client gone, dropping message: {e}")
        else:
            logger.error(f"Error sending personal message: {e}")


async def broadcast(message: str, skip_connection_id: str = ""):
    """Broadcast a message to all connected clients, except ``skip_connection_id`` when given."""
    if not _active_connections:
        return

    disconnected = []
    for connection_id, info in _active_connections.items():
        if connection_id == skip_connection_id:
            continue
        try:
            await info.ws.send_text(message)
        except Exception as e:
            logger.error(f"Error broadcasting to {connection_id}: {e}")
            disconnected.append(connection_id)

    # Clean up disconnected clients
    for connection_id in disconnected:
        _active_connections.pop(connection_id, None)
        remove_registry_connection(connection_id)


async def send_entity_notification(entity_type: str, entity_id: str, op: str, entity_data: dict = None):
    """
    Send entity change notification.

    For CREATE: broadcasts to all connected clients
    For UPDATE/DELETE: sends only to explicit watchers

    Args:
        entity_type: Entity type (project, user, etc.)
        entity_id: Entity ID
        op: Operation type (create, update, delete)
        entity_data: Entity data dict (for create/update)
    """
    try:
        from flow_sdk.app.actions.watch_registry import get_watched_by

        entity_key = f"{entity_type}:{entity_id}"
        logger.debug(f"Entity notification: {entity_key}, op={op}")

        # Build notification message with TypeId format for to_entity
        message = {
            "message_type": "data_op_msg",
            "message_id": str(uuid4()),
            "to_entity": f"{entity_type}-{entity_id}",
            "op": op,
        }

        # Include data for create/update
        if op in ["create", "update"] and entity_data:
            message["data"] = entity_data

        message_json = json.dumps(message)

        # Determine recipients
        active_conns = get_active_connections()
        recipients = None

        if op == "create":
            # Broadcast creates to all connected clients
            recipients = set(active_conns.keys())
            logger.debug(f"Broadcasting {op} to {len(recipients)} clients")
        else:
            # Send updates/deletes only to explicit watchers
            recipients = get_watched_by(entity_key)
            logger.debug(f"Sending {op} to {len(recipients)} watchers of {entity_key}")

        if not recipients:
            logger.debug(f"No recipients for {entity_key} ({op})")
            return

        # Send to all recipients
        sent_count = 0
        for connection_id in recipients:
            ws = active_conns.get(connection_id)
            if ws:
                try:
                    await ws.send_text(message_json)
                    sent_count += 1
                except Exception as e:
                    logger.error(f"Failed to send {op} notification to {connection_id}: {e}")

        logger.info(f"Sent {op} notification for {entity_key} to {sent_count}/{len(recipients)} clients")

    except Exception as e:
        logger.error(f"Error sending entity notification: {e}", exc_info=True)


_tab_ready_tasks: "set[asyncio.Task]" = set()


def _announce_tab_ready(connection_id: str, info: ConnectionInfo) -> None:
    """Emit `app.tab.ready` for a connection the first time it reports a context.

    `browser_context` is the right frame, not `presence`: `presence` goes out the
    instant the socket opens, while `browser_context` carries the current URL and
    is re-sent on every navigation (`App.tsx`) — so the first one means a route
    has actually loaded, not merely that the app started mounting.

    Detached: the emit waits for the system content index (`system_content_ready`),
    which may still be running for the first tab of a boot, and the socket loop
    must not stall behind it.
    """
    if info.tab_ready_announced:
        return
    info.tab_ready_announced = True
    task = asyncio.get_running_loop().create_task(_emit_tab_ready(connection_id))
    _tab_ready_tasks.add(task)  # a task nobody references can be collected mid-flight
    task.add_done_callback(_tab_ready_tasks.discard)


async def _emit_tab_ready(connection_id: str) -> None:
    try:
        from flow_sdk.server.routes.bootstrap import system_content_ready
        from flow_sdk.tags import target_of
        from flow_sdk.tags.bus import make_tag_event, publish_tag
        from flow_sdk.utils.machine_id import local_entity_id

        await system_content_ready.wait()
        info = _active_connections.get(connection_id)
        if info is None:
            return  # the tab went away while the index was still landing
        event = publish_tag(
            make_tag_event(
                "app.tab.ready",
                target_of("compute_node", local_entity_id("compute_node")),
                {"connection_id": connection_id, "url": str(info.browser_context.get("url") or "")},
            )
        )
        logger.info("[app.tab.ready] emitted event_id=%s connection=%s", event.id, connection_id)
    except Exception:
        logger.exception("app.tab.ready signal failed")


async def handle_binary_message(connection_id: str, websocket: WebSocket, data: bytes) -> None:
    """Handle incoming binary WebSocket message (STREAM_MSG).

    Binary messages use msgpack encoding and are used for streaming data
    (file uploads, binary data transfer, etc.).

    Ported from FlowPad: flowpad/hub/routers/websocket.py binary handling.
    Desktop stub: logs the binary message. Full msgpack decoding can be
    added when WSBinaryStream support is needed.
    """
    logger.debug(f"Binary message from {connection_id}: {len(data)} bytes")

    # Try to decode as msgpack if available
    try:
        import msgpack

        decoded = msgpack.unpackb(data, raw=False)
        logger.debug(f"Binary msgpack message from {connection_id}: {type(decoded)}")

        # If it has a message_type, handle it
        if isinstance(decoded, dict):
            msg_type = decoded.get("message_type", "")
            if msg_type == "stream_msg":
                # Stream messages are for binary data transfer
                # Desktop mode: acknowledge receipt
                logger.info(f"Stream message from {connection_id}: {len(data)} bytes")
    except ImportError:
        logger.debug(f"msgpack not available, cannot decode binary message from {connection_id}")
    except Exception as e:
        logger.warning(f"Failed to decode binary message from {connection_id}: {e}")


def _terminal_lane(message_data: dict) -> str | None:
    """The terminal a ``terminal-command`` message is for, or None for every other message."""
    if message_data.get("message_type") != "rest_api_msg" or message_data.get("action") != "terminal-command":
        return None
    body = message_data.get("body")
    if not isinstance(body, dict):
        return None
    shell = body.get("shell_id") or body.get("session_id")
    return str(shell) if shell else None


async def _after(previous: asyncio.Task | None, message: Awaitable) -> None:
    """Run ``message`` once the terminal's previous message has finished, however it finished."""
    if previous is not None:
        await asyncio.gather(previous, return_exceptions=True)
    try:
        await message
    except Exception:
        logger.exception("terminal-command failed")


async def handle_json_message(connection_id: str, websocket: WebSocket, message_data: dict) -> bool:
    """
    Handle incoming JSON message.

    Returns False if client should disconnect (hangup), True otherwise.
    """
    if "message_type" not in message_data:
        logger.warning(f"Invalid message from {connection_id}: missing message_type")
        return True

    message_type = message_data.get("message_type")

    try:
        if message_type == "echo":
            # Echo the message back
            message_data["message_id"] = str(uuid4())
            await send_personal_message(json.dumps(message_data), websocket)

        elif message_type == "ping":
            # Respond with pong
            pong = {
                "message_type": "pong",
                "message_id": str(uuid4()),
                "text": message_data.get("text", "pong"),
            }
            await send_personal_message(json.dumps(pong), websocket)

        elif message_type == "broadcast":
            # Broadcast to all connected clients
            broadcast_msg = {
                "message_type": "broadcast",
                "message_id": str(uuid4()),
                "from_connection": connection_id,
                "content": message_data.get("content", ""),
            }
            await broadcast(json.dumps(broadcast_msg))

        elif message_type == "browser_context":
            # Per-tab data-context snapshot from the UI (current project /
            # process / workspace TypeIds, etc.). Fire-and-forget like
            # ``presence`` — the client never awaits a reply. Agents read
            # this via ``flow context list``.
            info = _active_connections.get(connection_id)
            if info is not None:
                info.is_tab = True  # only the UI sends this
                ctx = message_data.get("context")
                if isinstance(ctx, dict):
                    info.browser_context = ctx
                    _announce_tab_ready(connection_id, info)
                    # Mirror remote entities in this context to hub watches so
                    # the hub fans their updates back to us (cross-user live
                    # updates). Cloud-facing + best-effort, in the background: it loads every
                    # context entity and may call the hub, and this lane carries the terminals.
                    from flow_sdk.cloud_client.context_watch import browser_context_watch

                    browser_context_watch.submit(connection_id, ctx)

        elif message_type == "ui_command_result":
            from flow_sdk.notifications.tab_script import script_answered  # noqa: PLC0415

            script_answered(message_data, connection_id)

        elif message_type == "presence":
            # Per-tab visibility/focus update from the UI. Fire-and-forget:
            # the client sends via raw WebSocket.send and never awaits a reply,
            # so emitting a response_msg here would only produce "unknown
            # request" warnings on the client. Tests that need a sync barrier
            # use a follow-up `ping` (which echoes a `pong`).
            info = _active_connections.get(connection_id)
            if info is not None:
                info.is_tab = True  # only the UI sends this
                info.confirms_shows = True
                visible = message_data.get("visible")
                focused = message_data.get("focused")
                if isinstance(visible, bool):
                    info.visible = visible
                if isinstance(focused, bool):
                    info.focused = focused
                info.last_presence_at = time.monotonic()

        elif message_type == "hangup":
            # Client requests disconnect
            logger.info(f"Client {connection_id} requested hangup")
            return False

        elif message_type == "rest_api_msg":
            # Handle REST API message over WebSocket
            message_context = contextvars.copy_context()
            await message_context.run(handle_rest_message, connection_id, websocket, message_data)

        elif message_type == "oauth_msg":
            # Handle OAuth messages - forward to target or log
            oauth_request_id = message_data.get("oauth_request_id")
            status = message_data.get("status")
            logger.info(f"OAuth message from {connection_id}: request_id={oauth_request_id}, status={status}")
            # In desktop mode, OAuth messages are logged but not forwarded
            # (no multi-user OAuth coordination needed)
            response = {
                "message_type": "response_msg",
                "message_id": str(uuid4()),
                "response_message_id": message_data.get("message_id"),
                "status": "ok",
                "data": {"received": True, "oauth_request_id": oauth_request_id},
            }
            await send_personal_message(json.dumps(response), websocket)

        elif message_type == "entity_msg":
            # Handle entity-scoped messages - forward to target entity watchers or log
            to_entity = message_data.get("to_entity")
            from_entity = message_data.get("from_entity")
            logger.info(f"Entity message from {connection_id}: from={from_entity}, to={to_entity}")

            # Forward to watchers of the target entity if any
            if to_entity:
                try:
                    from flow_sdk.app.actions.watch_registry import get_watched_by

                    entity_key = (
                        to_entity
                        if isinstance(to_entity, str)
                        else f"{to_entity.get('type', '')}-{to_entity.get('id', '')}"
                    )
                    watchers = get_watched_by(entity_key)
                    active_conns = get_active_connections()
                    forwarded = 0
                    for watcher_id in watchers:
                        if watcher_id != connection_id:  # Don't echo back to sender
                            ws = active_conns.get(watcher_id)
                            if ws:
                                try:
                                    await ws.send_text(json.dumps(message_data))
                                    forwarded += 1
                                except Exception as e:
                                    logger.warning(f"Failed to forward entity_msg to {watcher_id}: {e}")
                    logger.debug(f"Forwarded entity_msg to {forwarded} watchers of {entity_key}")
                except Exception as e:
                    logger.warning(f"Error forwarding entity_msg: {e}")

        else:
            logger.warning(f"Unknown message type from {connection_id}: {message_type}")
            error_response = {
                "message_type": "response_msg",
                "response_message_id": message_data.get("message_id"),
                "status": "error",
                "error": f"Unknown message type: {message_type}",
            }
            await send_personal_message(json.dumps(error_response), websocket)

        return True

    except Exception as e:
        # Client disconnected mid-handling → normal; don't ERROR, and don't try
        # to send an error_response (that send would fail too). Let the outer
        # endpoint loop handle disconnect cleanup.
        if _is_client_gone(e):
            logger.debug(f"Message handling stopped — client gone ({connection_id}): {e}")
            return False
        logger.error(f"Error handling message from {connection_id}: {type(e).__name__}: {e}")
        error_response = {
            "message_type": "response_msg",
            "response_message_id": message_data.get("message_id"),
            "status": "error",
            "error": str(e),
        }
        try:
            await send_personal_message(json.dumps(error_response), websocket)
        except Exception:
            pass
        return True


def _dispatch_pty_ws_lifecycle(connection_id: str, event: str, reason: str | None = None) -> None:
    """Drive the backend PTY connection-membership FSM on a WS lifecycle event.

    ``event="connect"`` resumes parked subscriptions (``on_ws_connect``);
    ``event="disconnect"`` parks them (``on_ws_disconnect``). Imported lazily to
    avoid a server<-compute import cycle at module load. Membership lives entirely
    in the backend, driven by these two transport events.

    ``reason`` (disconnect only) records HOW the transport ended — clean close
    frame vs abort — so a parked stream names its cause (FLOWPAD-1935).
    """
    try:
        import asyncio

        from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry

        if event == "connect":
            asyncio.ensure_future(pty_registry.on_ws_connect(connection_id))
        else:
            asyncio.ensure_future(pty_registry.on_ws_disconnect(connection_id, reason or "unknown"))
    except Exception as e:
        logger.warning(f"PTY membership FSM '{event}' failed for {connection_id}: {e}")


async def _cleanup_connection(connection_id: str, disconnect_reason: str) -> None:
    """Drop everything held for a connection id whose socket ended."""
    # Clean up connection
    _active_connections.pop(connection_id, None)
    remove_registry_connection(connection_id)
    from flow_sdk.notifications.tab_script import tab_closed  # noqa: PLC0415

    tab_closed(connection_id)

    # Clean up watches
    from flow_sdk.app.actions.watch_registry import cleanup_connection

    cleanup_connection(connection_id)

    # A file watch owns a task and a thread, not just a registry row: end
    # the folder loops this connection was the last to listen to.
    from flow_sdk.actions.fs.file_watch import release_unwatched

    release_unwatched()

    # Release this connection's hub context-watches (unwatch any entity no
    # other connection still holds in context).
    from flow_sdk.cloud_client.context_watch import browser_context_watch

    browser_context_watch.on_disconnect(connection_id)

    # Park this connection's PTY subscriptions (kept, not closed) so a
    # reconnect of the same id auto-restores delivery. PTYs stay alive.
    _dispatch_pty_ws_lifecycle(connection_id, "disconnect", disconnect_reason)
    forget_keystroke_nodes(connection_id)

    logger.info(
        f"Client {connection_id} removed (reason={disconnect_reason}). "
        f"Remaining connections: {len(_active_connections)}"
    )


@websocket_router.websocket("/api/v1/connect/ws/{connection_id}")
async def websocket_endpoint(websocket: WebSocket, connection_id: str):
    """
    WebSocket endpoint for client connections.

    Accepts connections at /api/v1/connect/ws/{connection_id} and handles JSON messages.

    Message Types:
    - echo: Echo message back to client
    - ping: Send ping, receive pong
    - broadcast: Send message to all connected clients
    - hangup: Close connection
    """
    logger.info(f"WebSocket endpoint called for connection_id={connection_id}")
    try:
        await websocket.accept()
        logger.info(f"WebSocket accepted for connection_id={connection_id}")
    except Exception as e:
        logger.error(f"Failed to accept WebSocket for connection_id={connection_id}: {e}")
        return

    _active_connections[connection_id] = ConnectionInfo(ws=websocket)
    add_registry_connection(connection_id, websocket)

    logger.info(f"Client {connection_id} connected. Total connections: {len(_active_connections)}")

    # Resume any PTY subscriptions this connection_id parked on its previous
    # socket (sleep/wake reconnect); no-op for a fresh connection.
    _dispatch_pty_ws_lifecycle(connection_id, "connect")

    # Send connection confirmation
    confirmation = {
        "message_type": "response_msg",
        "message_id": str(uuid4()),
        "status": "ok",
        "data": {
            "connection_id": connection_id,
            "message": "Connected to Flowpad WebSocket server",
        },
    }
    await send_personal_message(json.dumps(confirmation), websocket)

    # How the transport ended — the clean-close vs abort discriminator that the
    # frozen-terminal RCA (FLOWPAD-1935) was missing. Close code 1000/1001 means
    # the peer sent a proper close frame; 1006/receive-error means the TCP
    # connection died without one (the client may not know it's gone).
    disconnect_reason = "endpoint_exit"
    # `pty` toplog: slow messages block this connection's whole lane (every later
    # keystroke/resize waits behind them). Logged at most once a second, with the
    # count of slow messages folded in.
    slow_logged_at = 0.0
    slow_since_log = 0
    # One lane per terminal: its terminal-commands run in order, off this loop.
    terminal_lanes: dict[str, asyncio.Task] = {}
    # REST calls in flight on this socket: each answers on its own, held here until it finishes.
    rest_calls: set[asyncio.Task] = set()

    async def handle_timed(message_data: dict) -> bool:
        """Handle one message, timed wherever it runs: inline, in its terminal's lane or as its
        own REST task. Timed only inline, a slow REST call or terminal command left no line."""
        nonlocal slow_logged_at, slow_since_log
        handle_t0 = time.monotonic() if toplog.is_on("pty") else 0.0
        continue_loop = await handle_json_message(connection_id, websocket, message_data)
        now = time.monotonic()
        handle_ms = (now - handle_t0) * 1000 if handle_t0 else 0.0
        if handle_ms > 100:
            slow_since_log += 1
            if now - slow_logged_at >= 1.0:
                slow_logged_at = now
                # ``sub_path`` + the body's ``shell_id``, never the body itself: a
                # ``terminal-command`` body carries the user's keystrokes.
                body = message_data.get("body")
                toplog.log(
                    "pty",
                    "ws_slow_message connection=%s type=%s action=%s sub_path=%s shell=%s ms=%.0f slow_in_window=%s",
                    connection_id,
                    message_data.get("message_type"),
                    message_data.get("action"),
                    message_data.get("sub_path"),
                    body.get("shell_id") if isinstance(body, dict) else None,
                    handle_ms,
                    slow_since_log,
                )
                slow_since_log = 0
        return continue_loop

    try:
        while True:
            # Receive message (text or binary)
            try:
                message = await websocket.receive()
            except Exception as e:
                disconnect_reason = f"receive_error:{type(e).__name__}"
                break

            msg_type = message.get("type", "")

            if msg_type == "websocket.disconnect":
                disconnect_reason = f"disconnect_msg code={message.get('code')}"
                break

            # Handle binary messages (STREAM_MSG - msgpack encoded)
            if msg_type == "websocket.receive" and "bytes" in message and message["bytes"]:
                await handle_binary_message(connection_id, websocket, message["bytes"])
                continue

            # Handle text messages (JSON)
            raw_data = message.get("text", "")
            if not raw_data:
                continue

            try:
                message_data = json.loads(raw_data)
            except json.JSONDecodeError as e:
                logger.warning(f"Invalid JSON from {connection_id}: {e}")
                # Can't respond with response_message_id since JSON parsing failed
                error_response = {
                    "message_type": "response_msg",
                    "message_id": str(uuid4()),
                    "status": "error",
                    "error": f"Invalid JSON: {str(e)}",
                }
                try:
                    await send_personal_message(json.dumps(error_response), websocket)
                except Exception:
                    break
                continue

            lane = _terminal_lane(message_data)
            if lane:
                # A terminal start takes seconds (spawn + stream replay seq); awaited here it held
                # every later message on this connection — restoring 12 terminals left a resize
                # waiting 3.4s. Ordered per terminal, so a shell's input still follows its start.
                terminal_lanes[lane] = asyncio.create_task(_after(terminal_lanes.get(lane), handle_timed(message_data)))
                continue

            if message_data.get("message_type") == "rest_api_msg":
                # A slow call awaited here held every later request on this socket: a terminal open
                # answered in 137 ms, 4.1 s after it was sent (2026-12-13). Each call answers on its own.
                call = asyncio.create_task(handle_timed(message_data))
                rest_calls.add(call)
                call.add_done_callback(rest_calls.discard)
                continue

            continue_loop = await handle_timed(message_data)
            if not continue_loop:
                disconnect_reason = "send_failed_client_gone"
                break

    except WebSocketDisconnect as e:
        disconnect_reason = f"ws_disconnect code={getattr(e, 'code', 'unknown')}"
        logger.info(f"Client {connection_id} disconnected")
    except Exception as e:
        disconnect_reason = f"error:{type(e).__name__}"
        logger.error(f"Error in WebSocket connection {connection_id}: {e}")
    finally:
        # A newer socket may hold this connection id by now (a page that redialed
        # after sleep while this one was still open). The cleanup is keyed by the
        # id, so running it for a superseded socket would unregister the live
        # one and park its terminals: the page stays connected and hears nothing.
        current = _active_connections.get(connection_id)
        if current is not None and current.ws is not websocket:
            logger.info(
                f"Client {connection_id}: superseded socket closed (reason={disconnect_reason}); "
                "a newer socket holds this id, nothing to clean up"
            )
        else:
            await _cleanup_connection(connection_id, disconnect_reason)


def get_connection_count() -> int:
    """Get count of active connections."""
    return len(_active_connections)
