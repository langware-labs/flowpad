"""A request from a deployed agent's own process on this computer is made to the hub as that agent.

The ``flow`` commands name their process (``X-Flow-Process-Id``); whatever the request then sends the hub -- an
action reflected there, a channel send -- carries the agent's name (``flow_sdk/cloud_client/acting_agent.py``).
"""

from __future__ import annotations

import logging

from flow_sdk.cloud_client.acting_agent import acting_as

logger = logging.getLogger(__name__)

PROCESS_HEADER = b"x-flow-process-id"


class ActingAgentMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        process_id = dict(scope.get("headers") or ()).get(PROCESS_HEADER) if scope["type"] == "http" else None
        if not process_id:
            return await self.app(scope, receive, send)
        from flow_sdk.ingest.acting_agent import acting_agent_of_process  # noqa: PLC0415

        try:
            agent_id = await acting_agent_of_process(process_id.decode("latin-1"))
        except Exception as e:  # noqa: BLE001 -- the request still runs, as the login; the hub then refuses what is the agent's
            logger.warning("could not tell which agent process %s speaks as: %s", process_id, e)
            agent_id = ""
        with acting_as(agent_id):
            await self.app(scope, receive, send)
