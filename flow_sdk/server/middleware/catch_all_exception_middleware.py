"""Catch-all exception middleware for minihub.

Catches any unhandled exceptions that escape the request pipeline and
returns them as ApiFailResponse JSON instead of raw 500 errors.

Ported from FlowPad: flowpad/hub/middleware/catch_all_exception_middleware.py
Simplified for desktop — no auth context or telemetry.
"""

import logging
import traceback

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

# Default request timeout in seconds (5 minutes)
DEFAULT_REQUEST_TIMEOUT = 300


class CatchAllExceptionMiddleware:
    """Pure ASGI catch-all exception middleware — returns ApiFailResponse on unhandled errors.

    Pure ASGI (not ``BaseHTTPMiddleware``) so responses are not wrapped in a
    streaming task group / memory channel and keep their ``Content-Length``
    without extra post-header scheduling hops.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def _send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception as exc:
            logger.error(
                f"Unhandled exception in {scope.get('method', '')} {scope.get('path', '')}: {exc}\n"
                f"{traceback.format_exc()}"
            )
            if response_started:
                raise
            response = JSONResponse(
                status_code=500,
                content={
                    "status": "FAIL",
                    "message": f"Internal server error: {str(exc)}",
                    "data": None,
                },
            )
            await response(scope, receive, send)
