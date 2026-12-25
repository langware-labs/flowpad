#!/usr/bin/env python3
"""
Run script for the flow server.

Usage:
    python -m flow_sdk.server.run
"""

import faulthandler
import logging
import os
import signal
import sys
import time
from pathlib import Path

# Direct script execution needs the directory containing the flow_sdk package.
# Never add flow_sdk itself: its secrets package would shadow stdlib secrets.
_repo_root = str(Path(__file__).resolve().parents[2])
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

# On Windows the console/stdio defaults to a legacy code page (e.g. cp1252),
# so a log line carrying non-ASCII text — a Hebrew project path, an exception
# traceback referencing one — raises UnicodeEncodeError ("charmap") inside the
# logging StreamHandler, which then silently drops the record. Force UTF-8 on
# stdio before anything logs so those tracebacks reach the captured backend log
# instead of vanishing. No-op on platforms that already default to UTF-8.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="backslashreplace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass

# Boot progress before the heavy imports, not after them. stderr is the server
# log, and the monitor / desktop gate extend their wait for a slow boot only
# while that log grows — an import phase that logs nothing would look hung.
from flow_sdk import boot_progress, log_writer

log_writer.install()  # before anything takes hold of sys.stderr
boot_progress.start(sys.stderr)

import uvicorn
from dotenv import load_dotenv
from filelock import FileLock

# A named logger, never the module-level `logging.info(...)` helpers: those
# install a root handler in the DEFAULT format on first use, and that first
# use (raising RLIMIT_NOFILE) happens before app.py's basicConfig — which then
# silently becomes a no-op and the server log loses its timestamps.
log = logging.getLogger(__name__)

_lock: FileLock | None = None  # kept alive for the process lifetime


def _raise_nofile_soft_limit(min_soft: int = 4096) -> None:
    """Raise the process file-descriptor soft limit when the OS permits it."""
    try:
        import resource
    except ImportError:
        return

    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = min(max(soft, min_soft), hard)
        if target > soft:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
            log.info("[startup] Raised RLIMIT_NOFILE soft limit from %s to %s", soft, target)
    except (OSError, ValueError) as exc:
        log.warning("[startup] Could not raise RLIMIT_NOFILE: %s", exc)


def _pid_alive(pid: int) -> bool:
    """Return True if the process with the given PID is still running.

    Delegates to ``pid_probe`` (stdlib-only, safe to import this early). Do not
    inline ``os.kill(pid, 0)`` here: on Windows that delivers a console Ctrl-C
    rather than probing, so the stale-lock check would signal the very backend
    it is asking about — or this process.
    """
    from flow_sdk.pid_probe import pid_is_alive

    return pid_is_alive(pid)


def _acquire_singleton_lock() -> bool:
    """Acquire the per-instance backend lock (see ``flow_sdk.singleton_lock``).

    Returns True if the lock was acquired, False if another backend is running.
    Set FLOWPAD_SKIP_LOCK=true to bypass (for isolated test servers).
    """
    if os.environ.get("FLOWPAD_SKIP_LOCK", "").lower() == "true":
        log.info("[singleton] Lock skipped (FLOWPAD_SKIP_LOCK=true)")
        return True

    global _lock
    from flow_sdk import singleton_lock
    from flow_sdk.instance_settings import get_instance_settings

    settings = get_instance_settings()
    _lock = singleton_lock.acquire(
        settings.server_lock_path, settings.server_pid_path, _pid_alive, logging.getLogger(), "Server"
    )
    return _lock is not None


def _release_singleton_lock() -> None:
    if _lock and _lock.is_locked:
        from flow_sdk import singleton_lock
        from flow_sdk.instance_settings import get_instance_settings

        singleton_lock.release(_lock, get_instance_settings().server_pid_path)
        log.info("[singleton] Lock released: pid=%d", os.getpid())


# Load environment variables (guard against PyInstaller bundle where find_dotenv fails)
#
# ``override=True`` is load-bearing for the dev/prod dual-instance setup: the
# per-instance ``.env.local`` MUST win over whatever is already in the ambient
# environment. Without it, an ambient ``SQLITE_DATABASE_PATH`` (or any other
# override var) silently shadows ``.env.local`` — e.g. a dev backend inherits
# the prod ``SQLITE_DATABASE_PATH`` and the two instances end up sharing one
# database, clobbering each other's conversation projections.
try:
    from dotenv import find_dotenv

    # FLOWPAD_SKIP_DOTENV: opt-out for isolated test subprocesses that pin
    # LOCAL_SERVER_PORT / SQLITE_DATABASE_PATH via Popen env — without this,
    # ``override=True`` would clobber those back to .env.local's values.
    if os.environ.get("FLOWPAD_SKIP_DOTENV", "").lower() != "true":
        env_name = os.getenv("ENV", ".env.local")
        env_file = find_dotenv(env_name)
        load_dotenv(env_file, override=True)
except (FileNotFoundError, OSError):
    pass

# Only AFTER the .env file is loaded: env_probe imports ``flow_sdk.config``, whose
# ``default_service_config`` reads the environment ONCE, at import. Imported above the
# load_dotenv, it froze FLOWPAD_HUB_URL before .env.<instance>.local could set it, so a
# backend pointed at another hub silently talked to the default one.
from flow_sdk.core.capabilities.env_probe import adopt_terminal_path, start_terminal_path_capture  # noqa: E402

# Build the per-instance settings singleton now that .env.local is loaded.
# Anything imported below that touches FLOW_HOME / .flow paths goes through
# get_instance_settings() and sees the right dev/test/prod resolution.
#
# Drop any stale cache first: ``flow_sdk.config`` constructs
# ``default_service_config = ServiceConfig()`` at module-load time, whose
# ``apply_desktop_config`` validator calls ``get_instance_settings()`` before
# we've had a chance to load .env.local. Without resetting, we'd be locked
# into prod (FLOWPAD_DEV unset at the early call) — both prod and dev
# backends would race for the same ``server.lock`` instead of using their
# distinct ``server.lock`` / ``dev_server.lock`` paths.
from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings  # noqa: E402

reset_instance_settings()
get_instance_settings()


def _register_stack_dump(target: Path) -> None:
    """Dump every thread's stack to ``target`` on SIGUSR1.

    A hung request shows up as a live server that answers everything except
    the one route, and on macOS py-spy needs root, so without this the only
    way to see where the loop or a thread-pool worker sits is to infer it.
    ``kill -USR1 <server_pid>`` appends one dump per signal.
    """
    if not hasattr(signal, "SIGUSR1") or not hasattr(faulthandler, "register"):
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        stream = open(target, "a", encoding="utf-8")  # noqa: SIM115 - lives as long as the process
    except OSError as exc:
        log.warning("[startup] Stack-dump signal not registered: %s", exc)
        return
    faulthandler.register(signal.SIGUSR1, file=stream, all_threads=True)
    log.info("[startup] SIGUSR1 dumps all thread stacks to %s", target)


def _adopt_terminal_path(terminal_path) -> None:
    """Adopt the terminal's PATH before uvicorn spawns anything, saying what it added and what it cost."""
    waited = time.monotonic()
    added, why = adopt_terminal_path(terminal_path)
    took = f"waited {(time.monotonic() - waited) * 1000:.0f} ms"
    if why:
        print(f"[startup] PATH from the login shell NOT adopted ({took}): {why}. Running with the launch PATH.")
    else:
        print(f"[startup] PATH from the login shell ({took}) added {added}")


def main():
    """Start the minihub server."""
    startup_start = time.time()
    _raise_nofile_soft_limit()
    # The login shell costs ~1s; it runs while the app imports and lands before anything spawns.
    terminal_path = start_terminal_path_capture()

    if not _acquire_singleton_lock():
        print(f"[pid={os.getpid()}] Another server instance is already running. Exiting.")
        boot_progress.stop()
        sys.exit(0)

    settings = get_instance_settings()
    host = settings.host
    port = settings.port
    reload_enabled = settings.reload_enabled
    _register_stack_dump(settings.logs_dir / "server" / "stacks.log")

    from flow_sdk._version import __version__  # noqa: PLC0415

    # The version is in the log of every start: a diagnosis dates data by the version that wrote it.
    print(f"Starting Flowpad server version={__version__} at http://{host}:{port}")
    print(f"Bootstrap endpoint: http://{host}:{port}/api/v1/graph/bootstrap")
    if reload_enabled:
        print("Auto-reload: enabled (watching *.py files)")

    uvicorn_kwargs = {
        "host": host,
        "port": port,
        "log_level": "info",
    }
    if sys.platform == "win32":
        # A client hanging up mid-accept must not close the listener (win_loop.py).
        uvicorn_kwargs["loop"] = "flow_sdk.server.win_loop:ResilientProactorEventLoop"

    if reload_enabled:
        # Resolve watch directories relative to the repo root
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        uvicorn_kwargs["reload"] = True
        uvicorn_kwargs["reload_includes"] = ["*.py"]
        uvicorn_kwargs["reload_excludes"] = ["__pycache__/**/*"]
        uvicorn_kwargs["reload_dirs"] = [
            os.path.join(repo_root, "flow_sdk"),
            os.path.join(repo_root, "server"),
        ]
        target = "flow_sdk.server.app:app"
    else:
        # Import directly when not using reload
        from flow_sdk.server.app import _print_startup_timing, app

        # Show startup timing before starting the server
        _print_startup_timing()
        print("Uvicorn initialization starting...")

        total_startup = time.time() - startup_start
        print(f"Total startup time (until Uvicorn starts): {total_startup * 1000:.2f} ms\n")

        boot_progress.set_phase("uvicorn")
        target = app

    # Before uvicorn starts anything, so nothing spawns with the launch PATH. The lifespan's
    # capability sweep reads the login shell again later; that one is a refresh, not this.
    _adopt_terminal_path(terminal_path)
    _end_open_work_on_exit()
    uvicorn.run(target, **uvicorn_kwargs)
    _release_singleton_lock()


def _end_open_work_on_exit() -> None:
    """On SIGTERM/SIGINT end the running chat turns and the sign-ins that wait for a person first: uvicorn's
    graceful stop waits for every open response, and theirs stays open until they end (minutes)."""
    original = uvicorn.Server.handle_exit

    def handle_exit(self, sig, frame):
        from flow_sdk.builtin.agentic_process.agentic_process import stop_prompt_workers
        from flow_sdk.builtin.agentic_process.turn_cut import note_shutdown
        from flow_sdk.core.pending_change import stop_all

        note_shutdown()  # first: what ends from here on was cut by the app closing
        stop_prompt_workers()
        stop_all()
        log_writer.finish()  # uvicorn ends the process by raising the signal again, which skips atexit
        original(self, sig, frame)

    uvicorn.Server.handle_exit = handle_exit


if __name__ == "__main__":
    main()
