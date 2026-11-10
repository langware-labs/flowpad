"""
Hook management routes for the local server.
"""

import time

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .. import state

router = APIRouter()


@router.get("/api/hooks/output")
async def get_hook_output():
    """Get recent hook outputs."""
    outputs = await state.buffer_reporter.get_recent()
    return JSONResponse(content={"outputs": outputs})


@router.post("/api/hooks/report")
async def report_hook(data: dict):
    """
    Receive hook event data from flow hooks report command.

    This endpoint receives hook events and broadcasts to all registered reporters.

    Args:
        data: Hook event data (JSON from stdin)

    Returns:
        JSON response with success status
    """
    try:
        # Add timestamp if not present
        if "timestamp" not in data:
            data["timestamp"] = time.time()

        # Report to all registered reporters
        await state.reporter_registry.report_all(data)

        return JSONResponse(content={
            "success": True,
            "message": "Hook event recorded"
        })
    except Exception as e:
        return JSONResponse(
            content={"error": str(e)},
            status_code=500
        )

