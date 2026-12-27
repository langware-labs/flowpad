"""A request from a deployed agent's own process on this computer is made to the hub as that agent.

The ``flow`` commands name their process (``X-Flow-Process-Id``); whatever the request then sends the hub -- an
action reflected there, a channel send -- carries the agent's name (``flow_sdk/cloud_client/acting_agent.py``). A
process held to an allow list (a desk's support agent) takes a ticket's actions on the ticket it works only. What the request
does is done for that session (``request_context.calling_process``).
"""

from __future__ import annotations

import logging
import re

from starlette.responses import JSONResponse

from flow_sdk.cloud_client.acting_agent import acting_as
from flow_sdk.request_context.calling_process import called_by
from flow_sdk.responses.response import ApiFailResponse

logger = logging.getLogger(__name__)

PROCESS_HEADER = b"x-flow-process-id"
_TICKET_ACTION = re.compile(r"/conversation/([^/]+)/(?:guest_message|close|mark_solved)(?:/|$)")
OTHER_TICKET = "this agent acts only on the ticket it is working"


async def _on_another_ticket(process_id: str, path: str) -> bool:
    named = _TICKET_ACTION.search(path)
    if named is None:
        return False
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

    process = await AgenticProcess.get_by_id(process_id)
    if process is None or not (process.cli_config or {}).get("allowed_tools"):
        return False
    ticket = named.group(1).removeprefix("conversation-")
    return str(process.target_typeid_str or "") != f"conversation-{ticket}"


class ActingAgentMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        process_id = dict(scope.get("headers") or ()).get(PROCESS_HEADER) if scope["type"] == "http" else None
        if not process_id:
            return await self.app(scope, receive, send)
        from flow_sdk.ingest.acting_agent import acting_agent_of_process  # noqa: PLC0415

        if await _on_another_ticket(process_id.decode("latin-1"), scope.get("path") or ""):
            refusal = ApiFailResponse(message=OTHER_TICKET, status_code=403).model_dump(mode="json")
            return await JSONResponse(refusal, status_code=403)(scope, receive, send)
        try:
            agent_id = await acting_agent_of_process(process_id.decode("latin-1"))
        except Exception as e:  # noqa: BLE001 -- the request still runs, as the login; the hub then refuses what is the agent's
            logger.warning("could not tell which agent process %s speaks as: %s", process_id, e)
            agent_id = ""
        with acting_as(agent_id), called_by(process_id.decode("latin-1")):
            await self.app(scope, receive, send)
