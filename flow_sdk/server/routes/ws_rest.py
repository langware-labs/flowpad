"""REST API message handling over WebSocket for minihub.

Handles rest_api_msg messages by routing them to the graph request handler.
"""

import json
import logging
import traceback

from starlette.requests import Request
from starlette.websockets import WebSocket

from flow_sdk.api.messages import APIMessage, WSMessageType
from flow_sdk.builtin.agentic_process import transcript_cache
from flow_sdk.request_context.auth_info import AuthResult
from flow_sdk.request_context.execution_context import ExecutionContext, set_execution_context
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse

logger = logging.getLogger(__name__)


# The compute node a terminal's keystrokes go to, per (connection, terminal). A keystroke is
# the one message sent dozens of times a second, and reading its node's row again for each
# was most of its cost. Filled by the terminal's first key; dropped when a key fails (the
# next one reads the row again) and when the connection ends.
_keystroke_nodes: dict[str, dict[str, object]] = {}


def _keystroke_shell(api_message: APIMessage) -> str | None:
    if api_message.action != "terminal-command" or api_message.sub_path != "input":
        return None
    shell_id = (api_message.body or {}).get("shell_id")
    return str(shell_id) if shell_id else None


def forget_keystroke_nodes(connection_id: str) -> None:
    _keystroke_nodes.pop(connection_id, None)


def _caller_headers(websocket: WebSocket | None) -> list[tuple[bytes, bytes]]:
    """Who opened the socket, as the headers an HTTP request of theirs would carry: the handshake's own (the
    machine's token, the browser's cookie and origin) and the page key it presented, which a browser can only
    put in the socket's URL. A check that reads them then judges that caller as it does over HTTP: with none
    of them a worker passed for a person's click."""
    if websocket is None:
        return []
    from flow_sdk.server import page_state  # noqa: PLC0415

    headers = [h for h in websocket.scope["headers"] if h[0] not in (b"content-type", b"content-length")]
    key = page_state.presented_key(websocket)
    return [*headers, (page_state.HEADER.encode(), key.encode())] if key else headers


async def setup_rest_context(connection_id: str, message_json: dict, websocket: WebSocket | None = None) -> ExecutionContext:
    """Set up execution context for a REST API message over WebSocket."""
    api_message = APIMessage(**message_json)

    async def body_receive():
        json_body = json.dumps(api_message.body).encode("utf-8") if api_message.body else b"{}"
        return {
            "type": "http.request",
            "body": json_body,
            "more_body": False,
        }

    async def no_receive():
        return {
            "type": "http.request",
            "body": b"",
            "more_body": False,
        }

    receive = body_receive if api_message.body else no_receive

    request = Request(
        scope={
            "type": "http",
            "method": api_message.method or "GET",
            "path": api_message.api_path,
            "query_string": api_message.query_string.encode("utf-8") if api_message.query_string else b"",
            "headers": [(b"content-type", b"application/json"), *_caller_headers(websocket)],
        },
        receive=receive,
    )

    execution_context = ExecutionContext(False, None)
    await execution_context.setup(
        api_path=api_message.api_path,
        action=api_message.action,
        request=request,
        connection_id=connection_id,
        message_request_id=api_message.message_id,
        context_name="WS_REST",
    )

    # Publish the context BEFORE reading request info. get_current_request_info()
    # resolves via the execution-context contextvar — if we set it only at the
    # end (as before), the auth block below mutated a STALE RequestInfo from a
    # prior WS message (or None on the first), leaving THIS request's
    # request_info.user unset. handle_request then ran with no authenticated
    # user, so every mutation action (e.g. add_message) failed auth.
    set_execution_context(execution_context)

    # Set up local auth (allow all for minihub)
    req_info = get_current_request_info()
    if req_info:
        # WS-REST has no HTTP header; carry the per-call reflection opt-in from the
        # message itself (the HTTP path parses the ``Hub-Reflect`` header instead).
        req_info.hub_reflect = bool(getattr(api_message, "hub_reflect", False))
        # Same for the initiator: this socket IS the tab, so its id needs no header.
        if getattr(api_message, "carries_initiator", False):
            req_info.initiator_connection_id = connection_id
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
        from flow_sdk.server.middleware.request_transaction_middleware import _get_local_user_cached

        # Get or set the local user from the per-process cache. Same hot path
        # as the HTTP middleware (see request_transaction_middleware.py).
        try:
            local_user = await _get_local_user_cached()
            if local_user:
                req_info.user = local_user
        except Exception as e:
            logger.debug(f"[WS_REST] Failed to get local user: {e}")

        # Load the target entity if specified
        target_entity = None
        keystroke = _keystroke_shell(api_message)
        kept = _keystroke_nodes.get(connection_id, {}).get(keystroke) if keystroke else None
        if req_info.target_entity_typeid and req_info.target_entity_typeid.id:
            if kept is not None and getattr(kept, "id", None) == req_info.target_entity_typeid.id:
                target_entity = kept
            else:
                try:
                    entity_model = SchemaRegistry.get_entity_cls(req_info.target_entity_typeid.type)
                    if entity_model:
                        target_entity = await entity_model.get_by_typeid(req_info.target_entity_typeid)
                except Exception as e:
                    logger.debug(f"[WS_REST] Failed to load target entity: {e}")
                if keystroke and target_entity is not None:
                    _keystroke_nodes.setdefault(connection_id, {})[keystroke] = target_entity

        # Set auth result - allow all local requests
        req_info.auth_result = AuthResult(
            allowed=True,
            reason="local",
            target=target_entity,
            target_roles=["owner"],
            target_allowed_actions=["*"],
        )
        req_info.su = True

        # Set up minimal policies
        from flow_sdk.core.policy import PolicyResolver
        req_info.policies = PolicyResolver()

    return execution_context


async def handle_rest_message(connection_id: str, websocket: WebSocket, message_json: dict):
    """Handle REST API message over WebSocket."""
    from flow_sdk.server.routes.graph import handle_request

    api_message = APIMessage(**message_json)
    response = None
    execution_context = None

    # The same routing rule as HTTP (``route_to_hub``), decided before the desktop parses the
    # path: a hub-bound call is answered by the hub, verbatim, inside the usual response_msg.
    try:
        from flow_sdk.server.routes._hub_reflect import route_ws_to_hub  # noqa: PLC0415

        hub_answer = await route_ws_to_hub(
            api_message.method or "GET",
            api_message.api_path,
            api_message.query_string or "",
            api_message.body,
            bool(api_message.hub_reflect),
            quiet=bool(api_message.quiet),
        )
    except Exception as ex:  # noqa: BLE001 — a routing failure must not drop the message
        logger.error(f"[WS_REST] hub routing failed for {api_message.api_path}: {ex}")
        hub_answer = (500, {"status": "FAIL", "message": "Request error", "data": str(ex)})
    if hub_answer is not None:
        status, body = hub_answer
        if not (isinstance(body, dict) and "status" in body):
            # A FastAPI ``{"detail": ...}`` refusal, or a body that is not an envelope.
            detail = body.get("detail") if isinstance(body, dict) else body
            ok = 200 <= status < 300
            body = {"status": "SUCCESS" if ok else "FAIL", "message": "" if ok else str(detail), "data": body if ok else None}
        await websocket.send_text(
            json.dumps(
                {
                    "message_type": "response_msg",
                    "message_id": api_message.message_id,
                    "response_message_id": api_message.message_id,
                    "content": body,
                }
            )
        )
        return body

    try:
        execution_context = await setup_rest_context(connection_id, message_json, websocket)
        async with execution_context.transaction_scope():
            req_info = get_current_request_info()
            if not req_info:
                raise RuntimeError("Request info not found")

            if not req_info.request:
                raise RuntimeError("Request not found")

            response = await handle_request(req_info.request)

    except Exception as ex:
        logger.error(f"Error handling REST message: {ex}")
        logger.debug(f"Exception stack: {traceback.format_exc()}")
        response = ApiFailResponse[str](status_code=403, message="Request error", data=str(ex))

    finally:
        if not isinstance(response, ApiResponse) or isinstance(response, ApiFailResponse):
            _keystroke_nodes.get(connection_id, {}).pop(_keystroke_shell(api_message), None)
        if isinstance(response, ApiResponse):
            await transcript_cache.warm_for(response.data)
            json_data = response.model_dump()

            # Check if data contains an already-wrapped response_msg (stream/pty path)
            nested_msg = None
            if json_data and "data" in json_data:
                data = json_data.get("data")
                if (
                    data
                    and isinstance(data, dict)
                    and "message_type" in data
                    and data["message_type"] == WSMessageType.RESPONSE_MSG.value
                ):
                    nested_msg = data

            if nested_msg is not None:
                await websocket.send_text(json.dumps(nested_msg))
            elif api_message.message_id:
                # Wrap as response_msg so the TS pending-request resolver can match by
                # response_message_id. The full ApiResponse payload goes into `content`
                # so callers can inspect status/message/data as usual.
                response_msg = {
                    "message_type": "response_msg",
                    "message_id": api_message.message_id,
                    "response_message_id": api_message.message_id,
                    "content": json_data,
                }
                await websocket.send_text(json.dumps(response_msg))
            else:
                await websocket.send_text(json.dumps(json_data))
        elif response is not None:
            # Handle non-ApiResponse types (e.g., plain dicts)
            response_msg = {
                "message_type": "response_msg",
                "response_message_id": api_message.message_id,
                "content": response if isinstance(response, dict) else str(response),
            }
            await websocket.send_text(json.dumps(response_msg))

    return response
