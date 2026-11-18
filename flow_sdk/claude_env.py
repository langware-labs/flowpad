"""Small process-environment and cleanup helpers shared by the worker spawns and the instance tools."""

from __future__ import annotations

import os
import shutil
import stat
import sys
import time

# A process started from inside a Claude Code session inherits its session/IDE markers:
# the legacy bare ``CLAUDECODE`` and the 2.x ``CLAUDE_CODE_*`` family
# (``CLAUDE_CODE_CHILD_SESSION``, ``CLAUDE_CODE_SESSION_ID`` …) plus
# ``ENABLE_IDE_INTEGRATION``. A worker ``claude`` that sees them runs as a CHILD of
# that session — ``CLAUDE_CODE_CHILD_SESSION`` turns its transcript saving OFF, so a
# later ``--resume`` finds "No conversation found". Every spawn of a worker CLI
# strips the whole family through this one function.
CLAUDE_INHERITED_ENV_PREFIXES = ("CLAUDECODE", "CLAUDE_CODE_")
CLAUDE_INHERITED_ENV_VARS = ("ENABLE_IDE_INTEGRATION",)


def without_inherited_claude_session(env: "dict[str, str] | os._Environ[str]") -> dict[str, str]:
    """``env`` minus the parent Claude Code session's markers."""
    return {
        k: v
        for k, v in env.items()
        if not k.startswith(CLAUDE_INHERITED_ENV_PREFIXES) and k not in CLAUDE_INHERITED_ENV_VARS
    }


def _rmtree_onexc(func, path, exc):
    """Handle Windows errors during rmtree (file locks, reserved names)."""
    if not isinstance(exc, (PermissionError, OSError)):
        raise exc
    try:
        os.chmod(path, stat.S_IRWXU)
        time.sleep(0.1)
        func(path)
    except OSError:
        pass  # still locked or reserved device name – skip so cleanup proceeds


def _rmtree_safe(path) -> None:
    """rmtree with error handler: ``onexc`` from Python 3.12, ``onerror`` before it."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_rmtree_onexc)
    else:
        def _onerror(func, p, excinfo):
            _rmtree_onexc(func, p, excinfo[1])
        shutil.rmtree(path, onerror=_onerror)
