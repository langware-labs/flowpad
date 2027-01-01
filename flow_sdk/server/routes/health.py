"""
Health check routes - lightweight status endpoints.

Ported from FlowPad: flowpad/hub/routers/health_checks.py
"""

import platform
import sys

from fastapi import APIRouter

from flow_sdk.responses.response import ApiResponse, ApiResponseStatus, ApiSuccessResponse

health_router = APIRouter()


@health_router.get("/status")
def health_check():
    return ApiResponse[bool](data=True, message="Flowpad is up and running", status=ApiResponseStatus.SUCCESS)


@health_router.get("/version")
def health_version():
    """Return app version info.

    ``version`` must be the REAL installed package version: the Electron shell
    compares it against the on-disk install to decide whether an
    already-running backend can be adopted (reused) instead of killed and
    rebooted. A wrong value here forces a needless ~13s reboot on every
    launch after a crash/force-quit — or worse, adopts a stale backend.
    """
    from flow_sdk._version import __version__

    version_info = {
        "app": "flow-cli",
        "version": __version__,
        "python": sys.version,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "node": platform.node(),
    }
    return ApiSuccessResponse(data=version_info)


@health_router.get("/pty-output")
def pty_output():
    """Bytes each terminal printed in the last minute, the quiet ones left out. The desktop shell
    asks at a window freeze, to name the terminal that was printing (electron/hang-report.js)."""
    from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry

    printed = {key[2]: state.output_last_minute() for key, state in list(pty_registry.states.items())}
    return ApiSuccessResponse(data={shell_id: n for shell_id, n in printed.items() if n})
