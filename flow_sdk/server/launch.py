#!/usr/bin/env python3
"""Server launcher & monitor for flow-cli.

Keeps the minihub server alive in the background, restarts on crash,
and writes process info to ~/.flow/server.json for discovery by CLI,
hooks, and external tools.

Usage:
    python -m flow_sdk.server.launch [port]
"""

import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil
from filelock import FileLock

from flow_sdk import singleton_lock
from flow_sdk.instance_settings.base_settings import DEFAULT_PROD_PORT
from flow_sdk.server import failure_classification as fc
from flow_sdk.server.memory_probe import memory_snapshot, process_footprint
from flow_sdk.service_log import cleanup_old_logs, generate_timestamped_log_path


def _logs_base() -> Path:
    """Lazy logs-dir lookup via per-instance settings."""
    from flow_sdk.instance_settings import get_instance_settings

    return get_instance_settings().logs_dir


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

# Marker substrings used to validate that a PID actually belongs to our
# server / monitor (guards against recycled PIDs). The server marker is the
# full module name on purpose: a bare "flow_sdk.server" is a prefix of the
# monitor's own cmdline, so the monitor would pass the *server* check and
# could be killed, or restarted around, as if it were the backend.
_SERVER_CMD_MARKER = "flow_sdk.server.run"
_MONITOR_CMD_MARKER = "flow_sdk.server.launch"

# The backend this monitor spawned, retained so it can be polled and reaped.
# Without this the Popen is dropped and every exited child (a crash, or a
# backend that lost the server singleton lock) lingers as a zombie for the
# monitor's lifetime -- and a zombie pid still probes as "alive" to the
# stdlib pid check that discovery uses.
_server_child: subprocess.Popen | None = None

# Boot evidence for the child this monitor spawned. A backend that has never
# answered a health probe is "booting"; while it boots, growth of its own stderr
# log (imports, migrations, uvicorn startup) is what tells a slow-but-healthy
# boot on a weak machine apart from a hung one. The monitor does not count a
# failed probe toward the restart threshold while that log keeps growing, so a
# backend is never killed mid-import for being slow. Two bounds still end it:
# the threshold of consecutive probes with NO log growth (a stall), and
# BOOT_CEILING_SECONDS since the spawn (a backend that writes forever without
# ever coming up). Neither number is a wait to widen when a boot is slow: a boot
# that is really in progress extends itself on evidence.
_server_log_path: Path | None = None
_server_log_seen: int = 0
_server_booting: bool = False
_boot_started_at: float = 0.0
BOOT_CEILING_SECONDS = 600.0

# Deaths of the spawned backend before it ever answered a health probe, in a
# row. Reset by a healthy probe. The crash-loop bound (fc.CRASH_LOOP_LIMIT) is
# counted on this: a backend that never came up N times running is not going
# to on the N+1th, whatever the log says.
_boot_deaths: int = 0
# The last verdict the classifier gave for a death (fatal or not), for the
# crash-loop record and the log.
_last_verdict: fc.FailureVerdict | None = None

# Tail of the server log the classifier reads after a death.
FAILURE_LOG_TAIL_BYTES = 64 * 1024

# ``FLOWPAD_FORCE_START=true``: start even though a fatal record for the same
# runtime exists. The desktop app's "Retry anyway" clears the record instead;
# this is for a shell user who knows the cause was fixed outside our view (IT
# allowed the file).
ENV_FORCE_START = "FLOWPAD_FORCE_START"

#: Exit code of a monitor that stopped supervising because of a fatal failure.
EXIT_FATAL_FAILURE = 3

# Held for the monitor's lifetime; see acquire_monitor_singleton.
_monitor_lock: FileLock | None = None


# ---------------------------------------------------------------------------
# Logging (module-level logger, configured in launch_monitor)
# ---------------------------------------------------------------------------

log = logging.getLogger("flow.monitor")


# Set by `start_monitor_detached` on the monitor it spawns: the monitor log
# file its stdout and stderr were already pointed at, so `_setup_logging`
# writes to the same file instead of opening a second one — and does not add
# a stderr handler, which would be the same file twice.
ENV_MONITOR_LOG = "FLOWPAD_MONITOR_LOG"


def _setup_logging() -> None:
    """Configure timestamped file logging for the monitor process, plus stderr
    when stderr is not already the log file."""

    preopened = os.environ.get(ENV_MONITOR_LOG)
    if preopened:
        monitor_log_path = Path(preopened)
    else:
        monitor_log_dir = _logs_base() / "monitor"
        cleanup_old_logs(monitor_log_dir)
        monitor_log_path = generate_timestamped_log_path("monitor")

    handler = logging.FileHandler(str(monitor_log_path), encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(handler)
    if not preopened:
        log.addHandler(logging.StreamHandler(sys.stderr))
    # The monitor's handlers are the whole story. Propagation would hand every
    # record to the root logger too, whose default stderr handler (installed by
    # some import's module-level `logging.info`) now writes into the same file
    # — each line twice, in two formats.
    log.propagate = False
    log.setLevel(logging.INFO)


# ---------------------------------------------------------------------------
# Process utilities
# ---------------------------------------------------------------------------


def is_process_alive(pid: int, expected_name: str | None = None) -> bool:
    """Check if *pid* is alive and optionally contains *expected_name* in cmdline.

    Guards against recycled PIDs by inspecting the command line.
    """
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        if expected_name is not None:
            cmdline = " ".join(proc.cmdline())
            if expected_name not in cmdline:
                return False
        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False


def kill_process(pid: int, timeout: float = 5.0) -> bool:
    """SIGTERM → wait → SIGKILL.  Returns True if process was terminated."""
    try:
        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except psutil.TimeoutExpired:
                log.warning("Process PID=%d did not exit after SIGKILL", pid)
                return False
        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False


def start_detached_process(args: list[str], env: dict | None = None, stderr=None, stdout=None) -> subprocess.Popen:
    """Launch a fully detached subprocess that survives parent exit.

    Returns the Popen so a long-lived parent can poll and reap it.
    """
    # FLOWPAD-2112: whatever we start detached here (a backend, the monitor, the backend-only
    # respawn, a browser) is FlowPad infrastructure, never a worker — so it must not inherit the
    # worker-only FLOWPAD_WORKER signal. Were it to leak (a worker that itself runs `flow start`),
    # a human in a terminal that backend later spawns would be wrongly gated. The shared
    # `without_worker_signal` strips it in every env-copying spawn path, not only this one.
    from flow_sdk.utils.environment import without_worker_signal  # noqa: PLC0415

    proc_env = without_worker_signal(env)
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": stdout if stdout is not None else subprocess.DEVNULL,
        "stderr": stderr if stderr is not None else subprocess.DEVNULL,
        "env": proc_env,
    }
    if sys.platform == "win32":
        CREATE_NO_WINDOW = 0x08000000
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True

    return subprocess.Popen(args, **kwargs)


# ---------------------------------------------------------------------------
# Server management
# ---------------------------------------------------------------------------


def check_server_health(port: int, timeout: float = 2.0) -> bool:
    """GET http://127.0.0.1:{port}/health/status → 200?

    Carries the cookie-gate secret when this instance is gated. Without it the
    monitor is refused like any other keyless caller -- the gate has NO path
    exemptions, `/health/status` explicitly included -- and a 403 is
    indistinguishable from a dead server down here. The monitor then kills a
    perfectly healthy app, the replacement is refused for the same reason, and
    the instance restart-loops forever with a doubling backoff. That is not
    hypothetical: it is what every gated sandbox did until this line existed,
    silently destroying agent turns, terminals and pending device logins on
    every cycle.

    The token rides as the gate cookie, added by the opener
    `cookie_gate.install_gate_opener` installs when this module runs as the
    monitor; a token that cannot be read means a probe without it.
    """
    import urllib.error
    import urllib.request

    url = f"http://127.0.0.1:{port}/health/status"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError as e:
        # Distinguished from "no answer" on purpose. A gated instance that
        # refuses the monitor looks exactly like a crashed one from here, and
        # the only difference visible anywhere is this status code -- so it gets
        # said out loud rather than folded into a bare False.
        log.warning("Health check rejected with HTTP %s (gated instance without the secret?)", e.code)
        return False
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def start_server_process(port: int) -> int:
    """Start the minihub server as a detached process. Returns PID."""

    env = os.environ.copy()
    env["LOCAL_SERVER_PORT"] = str(port)
    env.pop(ENV_MONITOR_LOG, None)  # the monitor's own; the server has its own log

    server_log_dir = _logs_base() / "server"
    cleanup_old_logs(server_log_dir)
    server_log_path = generate_timestamped_log_path("server")

    # Both streams into the server log. stdout carries the boot's own account
    # of itself — the startup-timing report, "another instance is running" —
    # and used to be thrown away. `-u` so those lines land as they happen
    # (a file-bound stdout is block-buffered otherwise); a flag rather than
    # PYTHONUNBUFFERED so the server's own children don't inherit it.
    server_log = open(server_log_path, "a")  # noqa: WPS515 — fd inherited by child
    args = [sys.executable, "-u", "-m", "flow_sdk.server.run"]
    global _server_child, _server_log_path, _server_log_seen, _server_booting, _boot_started_at
    try:
        _server_child = start_detached_process(args, env=env, stdout=server_log, stderr=server_log)
    except OSError as exc:
        # CreateProcess refused the interpreter itself (policy, wrong architecture, gone):
        # there is no child and no log line -- the exception is the evidence.
        server_log.close()
        verdict = fc.classify_spawn_error(exc)
        if verdict.fatal:
            raise FatalBackendFailure(verdict, server_log=str(server_log_path)) from exc
        raise
    server_log.close()
    _server_log_path = Path(server_log_path)
    _server_log_seen = 0
    _server_booting = True
    _boot_started_at = time.monotonic()
    log.info("Started server process PID=%d on port %d (stdout+stderr → %s)", _server_child.pid, port, server_log_path)
    return _server_child.pid


def _mark_boot_done() -> None:
    """The spawned backend answered a health probe: from here on a failed probe is
    a hang, and log growth no longer excuses it."""
    global _server_booting, _boot_deaths
    _server_booting = False
    _boot_deaths = 0
    # A healthy backend proves the recorded failure (if any) no longer applies -- the record and the
    # server.json flag the desktop app and `flow status` read.
    try:
        if clear_failure_record("the backend became healthy") or _load_info().get("fatal_failure"):
            _set_info({"fatal_failure": False})
    except Exception:  # noqa: BLE001 -- bookkeeping, never a reason to drop supervision
        pass


def _boot_still_progressing() -> bool:
    """True when the backend this monitor spawned has never been healthy, its
    stderr log grew since the last look, and the boot ceiling is not exceeded.

    One look per call: the size seen is remembered, so two calls without a write
    in between answer False the second time. Safe against a log that vanished."""
    global _server_log_seen
    if not _server_booting or _server_log_path is None:
        return False
    booting_for = time.monotonic() - _boot_started_at
    if booting_for > BOOT_CEILING_SECONDS:
        log.warning("Server still not healthy %.0fs after spawn — boot ceiling reached", booting_for)
        return False
    try:
        size = _server_log_path.stat().st_size
    except OSError:
        return False
    grew = size > _server_log_seen
    if grew:
        log.info("Server still booting: %s grew to %d bytes (%.0fs since spawn)", _server_log_path, size, booting_for)
    _server_log_seen = size
    return grew


class FatalBackendFailure(Exception):
    """The backend died for a reason restarting cannot change (fc.FailureVerdict.fatal).

    Raised inside the monitor to stop supervising; ``record_fatal_failure`` has
    been (or will be) written for the desktop app by the time it propagates."""

    def __init__(self, verdict: fc.FailureVerdict, *, server_log: str | None = None):
        super().__init__(verdict.reason)
        self.verdict = verdict
        self.server_log = server_log


def failure_record_path() -> Path:
    """``server-failure.json`` next to server.json: the structured reason the
    monitor stopped, read by the desktop app (electron/fatal-failure.js)."""
    from flow_sdk.instance_settings import get_instance_settings

    return get_instance_settings().instance_dir / "server-failure.json"


def load_failure_record() -> fc.ServerFailureRecord | None:
    """The record on disk as a ``server.failure_record`` value, or None when there is
    none -- or when what is there is not one (a foreign or half-written file is
    logged and ignored, never acted on)."""
    import json

    from pydantic import ValidationError

    p = failure_record_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        return fc.ServerFailureRecord.from_json(data)
    except ValidationError as exc:
        log.warning("Ignoring %s: not a server failure record (%s)", p, str(exc).splitlines()[0])
        return None


def clear_failure_record(reason: str) -> bool:
    p = failure_record_path()
    try:
        p.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("Could not remove %s: %s", p, exc)
        return False
    log.info("Cleared fatal-failure record (%s)", reason)
    return True


def record_fatal_failure(verdict: fc.FailureVerdict, *, server_log: str | None, attempts: int) -> Path:
    """Write ``server-failure.json`` atomically. The desktop app shows it; the next
    monitor refuses to start the same runtime on it (``refuse_start_reason``)."""
    import json

    record = verdict.to_record(
        fingerprint=fc.runtime_fingerprint(),
        at=datetime.now(timezone.utc).isoformat(),
        attempts=attempts,
        server_log=server_log,
        monitor_pid=os.getpid(),
        engine_version=fc.runtime_fingerprint()["engine_version"],
    )
    p = failure_record_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(record.as_json(), indent=2), encoding="utf-8")
    os.replace(str(tmp), str(p))
    log.error(
        "FATAL backend failure (%s): %s -- restarts stopped, recorded in %s",
        verdict.kind,
        verdict.excerpt or verdict.reason,
        p,
    )
    return p


def refuse_start_reason(*, force: bool | None = None) -> str | None:
    """Why a backend must NOT be started now, or None.

    A fatal record for the SAME runtime fingerprint means nothing we can see has
    changed since the backend last died deterministically; starting it again
    reproduces the failure. A record for a different fingerprint (the runtime was
    repaired, the engine upgraded) is stale and is cleared here.
    """
    if force is None:
        force = os.environ.get(ENV_FORCE_START, "").lower() == "true"
    record = load_failure_record()
    if not record or not record.fatal:
        return None
    if not fc.same_fingerprint(record.fingerprint.model_dump(), fc.runtime_fingerprint()):
        clear_failure_record("runtime fingerprint changed since the failure")
        return None
    if force:
        clear_failure_record(f"{ENV_FORCE_START}=true")
        return None
    return (
        f"the backend was stopped after a fatal failure ({record.kind}) at {record.at} and the runtime "
        f"is unchanged: {record.reason} -- fix the cause, then retry from the desktop app "
        f"(or run with {ENV_FORCE_START}=true)"
    )


def _server_log_tail() -> str:
    if _server_log_path is None:
        return ""
    try:
        with open(_server_log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - FAILURE_LOG_TAIL_BYTES))
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _reap_server_child() -> None:
    """Collect the spawned backend if it has exited, so it never lingers as a zombie.

    A death is classified (fc.classify_server_log on the log tail): a fatal
    verdict, or the crash-loop bound, raises FatalBackendFailure so the monitor
    stops supervising instead of restarting the same failure."""
    global _server_child, _boot_deaths, _last_verdict
    if _server_child is not None and (rc := _server_child.poll()) is not None:
        pid = _server_child.pid
        log.warning("Server child PID=%d exited with code %s", pid, rc)
        _server_child = None
        verdict = fc.classify_server_log(_server_log_tail(), exit_code=rc)
        _last_verdict = verdict
        if _server_booting:
            _boot_deaths += 1
        server_log = str(_server_log_path) if _server_log_path else None
        if verdict.fatal:
            record_fatal_failure(verdict, server_log=server_log, attempts=_boot_deaths)
            raise FatalBackendFailure(verdict, server_log=server_log)
        if _server_booting and _boot_deaths >= fc.CRASH_LOOP_LIMIT:
            loop = fc.crash_loop_verdict(_boot_deaths, verdict)
            record_fatal_failure(loop, server_log=server_log, attempts=_boot_deaths)
            raise FatalBackendFailure(loop, server_log=server_log)
        log.warning("Server death classified as %s (%s); it will be restarted", verdict.kind, verdict.reason)


def _live_server_pid() -> int | None:
    """The backend to supervise right now, or None if nothing is running.

    ``server_pid`` is read fresh from disk: the backend is its only writer, so
    the file names whichever process holds the server singleton lock, not
    merely the one this monitor last spawned. A child still booting has not
    written the file yet, so a running child is the fallback.
    """
    pid = _load_info().get("server_pid")
    if pid and is_process_alive(pid, expected_name=_SERVER_CMD_MARKER):
        return pid
    if _server_child is not None and _server_child.poll() is None:
        return _server_child.pid
    return None


def _kill_server(pid: int) -> bool:
    """``kill_process``, then reap *pid* if it is the child this monitor spawned."""
    killed = kill_process(pid)
    if _server_child is not None and _server_child.pid == pid:
        _reap_server_child()
    return killed


def latest_server_log_tail(lines: int = 40) -> tuple[Path | None, str]:
    """The newest backend log (``<logs>/server/*.log``) and its last *lines* lines.

    For a caller that waited on health and got nothing: the backend writes only to
    this file, so on a cloud box -- where the CLI's own output is what reaches the
    serial console and the hub -- naming it is what makes a silent boot diagnosable.
    """
    try:
        logs = sorted((_logs_base() / "server").glob("*.log"), key=lambda f: f.stat().st_mtime)
    except OSError:
        return None, ""
    if not logs:
        return None, ""
    try:
        text = logs[-1].read_text(encoding="utf-8", errors="replace")
    except OSError:
        return logs[-1], ""
    return logs[-1], "\n".join(text.splitlines()[-lines:])


def wait_for_server_health(port: int, timeout: float = 10.0) -> bool:
    """Poll health endpoint every 0.5s until success or timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check_server_health(port, timeout=1.0):
            return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Server info helpers (thin wrappers around config.py)
# ---------------------------------------------------------------------------


def _load_info() -> dict:
    from flow_sdk.config import load_server_info

    return load_server_info()


def _set_info(data: dict) -> None:
    """Merge *data* into server.json. The backend writes ``server_pid``,
    ``server_create_time`` and ``generation`` itself; a whole-file save from a
    stale snapshot would erase them, so the monitor only ever merges."""
    from flow_sdk.config import set_server_info

    set_server_info(data)


# ---------------------------------------------------------------------------
# Monitor singleton lock
# ---------------------------------------------------------------------------


def _monitor_lock_paths() -> tuple[Path, Path]:
    from flow_sdk.instance_settings import get_instance_settings

    settings = get_instance_settings()
    return settings.monitor_lock_path, settings.monitor_pid_path


def _monitor_is_alive(pid: int) -> bool:
    return is_process_alive(pid, expected_name=_MONITOR_CMD_MARKER)


def acquire_monitor_singleton() -> bool:
    """Take the per-instance monitor lock, or report that another monitor holds it.

    The same protocol as the backend's (``flow_sdk.singleton_lock``): this is
    what keeps two monitors -- from any launcher, whether or not server.json
    names them -- from supervising one port and racing each other's backends.
    ``FLOWPAD_SKIP_LOCK=true`` bypasses it, as it does for the server.
    """
    if os.environ.get("FLOWPAD_SKIP_LOCK", "").lower() == "true":
        log.info("Monitor lock skipped (FLOWPAD_SKIP_LOCK=true)")
        return True

    global _monitor_lock
    lock_path, pid_path = _monitor_lock_paths()
    _monitor_lock = singleton_lock.acquire(lock_path, pid_path, _monitor_is_alive, log, "Monitor")
    return _monitor_lock is not None


def _release_monitor_lock() -> None:
    global _monitor_lock
    singleton_lock.release(_monitor_lock, _monitor_lock_paths()[1])
    _monitor_lock = None


# ---------------------------------------------------------------------------
# Monitor core
# ---------------------------------------------------------------------------


def _is_ancestor(pid: int) -> bool:
    """Check if *pid* is an ancestor of the current process.

    On Windows, .venv/Scripts/python.exe is a trampoline launcher that spawns
    the real Python interpreter as a child.  Popen.pid returns the trampoline
    PID, but os.getpid() returns the real child PID.  We must never kill our
    own ancestor — it would cascade and kill us.
    """
    try:
        current = psutil.Process()
        for parent in current.parents():
            if parent.pid == pid:
                return True
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return False


def ensure_monitor_singleton(port: int) -> None:
    """Kill a pre-lock monitor that server.json still names, then record ourselves."""
    info = _load_info()
    old_pid = info.get("monitor_pid")
    log.info("Loaded server info: monitor_pid=%s, server_pid=%s", old_pid, info.get("server_pid"))
    if old_pid and old_pid != os.getpid():
        if _is_ancestor(old_pid):
            log.info("Old monitor PID=%d is our ancestor (trampoline), skipping kill", old_pid)
        elif _monitor_is_alive(old_pid):
            log.info("Killing old monitor PID=%d", old_pid)
            kill_process(old_pid)

    _set_info(
        {
            "port": port,
            "monitor_pid": os.getpid(),
            # With monitor_pid, identifies THIS monitor (a reused pid has a later create time).
            "monitor_create_time": psutil.Process(os.getpid()).create_time(),
            "launch_iso_time": datetime.now(timezone.utc).isoformat(),
        }
    )


def monitor_loop(port: int, interval: float = 30.0) -> None:
    """Loop: sleep → health check → restart if needed.

    Ends only by raising: ``FatalBackendFailure`` when a death is classified as
    deterministic (or the crash-loop bound is reached) -- the record for the
    desktop app is already on disk by then -- or whatever ``time.sleep`` raises
    in tests.
    """
    consecutive_failures = 0
    restart_failure_threshold = 3
    max_backoff = 300.0  # 5 minutes
    last_resource_log = float("-inf")  # the first pass logs, also on a machine that booted a moment ago

    while True:
        # Sleep with backoff
        if consecutive_failures >= 3:
            backoff = min(2**consecutive_failures, max_backoff)
            log.warning("Backoff: sleeping %.1fs after %d failures", backoff, consecutive_failures)
            time.sleep(backoff)
        else:
            time.sleep(interval)

        _reap_server_child()

        # Log resource usage every 10 minutes
        now = time.monotonic()
        if now - last_resource_log >= 600.0:
            try:
                info = _load_info()
                server_pid = info.get("server_pid")
                if server_pid and is_process_alive(server_pid):
                    proc = psutil.Process(server_pid)
                    cpu = proc.cpu_percent(interval=0.2)
                    mem_mb = proc.memory_info().rss / (1024 * 1024)
                    # System totals alongside the server's own: that stays flat while
                    # the box fills up around it, so the process number alone cannot
                    # show memory pressure building.
                    log.info(
                        "Server PID=%d | CPU=%.1f%% | footprint=%.1fMB | RSS=%.1fMB | %s",
                        server_pid,
                        cpu,
                        process_footprint(server_pid) / (1024 * 1024),
                        mem_mb,
                        memory_snapshot(top_n=0),
                    )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            last_resource_log = now

        if check_server_health(port):
            _mark_boot_done()
            if consecutive_failures > 0:
                log.info("Server recovered after %d failures", consecutive_failures)
            consecutive_failures = 0
            continue

        server_pid = _live_server_pid()

        # A backend still booting and still writing its log is slow, not stuck:
        # this probe does not count. Only probes with no growth in between
        # accumulate toward the restart threshold.
        if server_pid and _boot_still_progressing():
            consecutive_failures = 0
            continue

        consecutive_failures += 1
        # Record the machine before deciding anything. A health check fails for want
        # of memory as often as for a real hang, and the two are indistinguishable
        # afterwards without this line. The monitor is a separate process, so it
        # still gets written when the server itself is too starved to log.
        log.warning(
            "Health check failed (attempt %d) | %s",
            consecutive_failures,
            memory_snapshot(),
        )

        if server_pid:
            if consecutive_failures < restart_failure_threshold:
                log.warning(
                    "Server PID=%d alive but health check failed — waiting for %d consecutive failures before restart",
                    server_pid,
                    restart_failure_threshold,
                )
                continue

            log.warning("Server PID=%d alive but unhealthy — killing", server_pid)
            _kill_server(server_pid)
            time.sleep(1)

        # Restart server. The new backend records its own pid in server.json
        # from its startup hook; the monitor writes nothing here.
        new_pid = start_server_process(port)

        if wait_for_server_health(port, timeout=10.0):
            _mark_boot_done()
            log.info("Server restarted successfully (PID=%d)", new_pid)
            consecutive_failures = 0
        else:
            log.warning("Server not healthy 10s after restart (PID=%d) — supervising its boot via its log", new_pid)


def launch_monitor(port: int) -> None:
    """Main entry point — runs IN the monitor process."""
    _setup_logging()
    log.info("Monitor starting (PID=%d, port=%d)", os.getpid(), port)

    if not acquire_monitor_singleton():
        return

    try:
        ensure_monitor_singleton(port)
        log.info("Singleton claimed, checking server health...")

        if check_server_health(port):
            log.info("Server already healthy on port %d — adopting it", port)
            clear_failure_record("a healthy server is running")
        elif (refusal := refuse_start_reason()) is not None:
            # The last backend died for a reason restarting cannot change, and nothing
            # about the runtime differs: do not reproduce it. The desktop app shows the
            # record and clears it on an explicit Retry; `flow start` prints this reason.
            log.error("Not starting the server: %s", refusal)
            _set_info({"fatal_failure": True})
            return
        else:
            # Kill any stale server process before starting a fresh one; this
            # frees the port on Windows where TIME_WAIT can block a new bind.
            stale_pid = _live_server_pid()
            if stale_pid:
                log.warning("Killing stale server PID=%d before restart", stale_pid)
                _kill_server(stale_pid)
                time.sleep(1)  # allow port to release

            start_server_process(port)

            if wait_for_server_health(port, timeout=15.0):
                _mark_boot_done()
            else:
                log.warning(
                    "Server not healthy within 15s — the monitor loop keeps waiting while its log grows (%s)",
                    _logs_base() / "server",
                )

        # Unconditionally: a monitor that finds a healthy server must supervise
        # it, not exit and leave server.json naming a dead monitor.
        log.info("Entering monitor loop...")
        monitor_loop(port)
    except FatalBackendFailure as exc:
        # Recorded already (record_fatal_failure) unless it came from a spawn
        # failure, which has no log to classify: record that here.
        if exc.verdict.source == "spawn":
            record_fatal_failure(exc.verdict, server_log=exc.server_log, attempts=_boot_deaths + 1)
        log.error("Monitor stopped supervising: %s", exc.verdict.reason)
        _set_info({"fatal_failure": True})
        raise
    except Exception:
        log.exception("Monitor crashed with unhandled exception")
        raise
    finally:
        _release_monitor_lock()


# ---------------------------------------------------------------------------
# CLI helpers (called from flow_cli.py)
# ---------------------------------------------------------------------------


def start_monitor_detached(port: int) -> int:
    """Launch the monitor as a detached process. Returns monitor PID.

    Writes port + launch time before spawning, never ``monitor_pid``: on
    Windows Popen.pid is the trampoline, not the interpreter, and the monitor
    records its real pid itself within milliseconds (``get_status`` falls back
    to the lock sidecar for that window).
    """
    _set_info({"port": port, "launch_iso_time": datetime.now(timezone.utc).isoformat()})

    # The monitor's stdout and stderr go into its log, the way the server's go
    # into the server log. Anything it says outside its logger — an interpreter
    # traceback before `_setup_logging`, an "Exception ignored in" — used to
    # vanish into DEVNULL.
    cleanup_old_logs(_logs_base() / "monitor")
    monitor_log_path = generate_timestamped_log_path("monitor")
    env = os.environ.copy()
    env[ENV_MONITOR_LOG] = str(monitor_log_path)
    monitor_log = open(monitor_log_path, "a")  # noqa: WPS515 — fd inherited by child
    try:
        child = start_detached_process(
            [sys.executable, "-u", "-m", "flow_sdk.server.launch", str(port)],
            env=env,
            stdout=monitor_log,
            stderr=monitor_log,
        )
    finally:
        monitor_log.close()
    return child.pid


def _is_this_instances(monitor: psutil.Process) -> bool:
    """Whether *monitor* was started as this instance, by the name and the Flowpad home in its env.

    A port is not an owner: an instance with no record falls back to prod's port, and a Flowpad session
    carries prod's, so ``flow stop`` there ended prod's monitor. An unreadable env is not ours.
    """
    from flow_sdk.instance_settings import get_instance_settings

    try:
        env = monitor.environ()
    except (psutil.Error, SystemError, OSError):
        return False
    user_home = env.get("USERPROFILE" if os.name == "nt" else "HOME") or Path.home()
    flow_home = Path(env.get("FLOW_HOME") or Path(user_home) / ".flow")
    settings = get_instance_settings()
    return (env.get("FLOW_INSTANCE") or "prod", flow_home) == (settings.instance_name, settings.flow_home)


def _scan_for_monitors(port: int) -> list[int]:
    """Pids of this instance's ``flow_sdk.server.launch <port>`` processes other than ourselves.

    The fallback that depends on neither server.json nor the sidecar: a
    monitor from before the lock existed, started by any launcher, is still
    found here so ``flow stop`` can end it.
    """
    me, wanted = os.getpid(), str(port)
    found: list[int] = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = proc.info["cmdline"] or []
            if proc.info["pid"] != me and _MONITOR_CMD_MARKER in cmd:
                idx = cmd.index(_MONITOR_CMD_MARKER)
                if idx + 1 < len(cmd) and cmd[idx + 1] == wanted and _is_this_instances(proc):
                    found.append(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


def _recorded_monitor_pid(info: dict) -> int | None:
    """The live monitor named by server.json or the lock sidecar, if any."""
    for pid in (info.get("monitor_pid"), singleton_lock.read_pid(_monitor_lock_paths()[1])):
        if pid and _monitor_is_alive(pid):
            return pid
    return None


def _monitor_pids(info: dict, port: int) -> list[int]:
    """Every live monitor for *port*, recorded or not. Exhaustive, so it scans."""
    recorded = _recorded_monitor_pid(info)
    candidates = dict.fromkeys(pid for pid in (recorded, *_scan_for_monitors(port)) if pid)
    return [pid for pid in candidates if pid == recorded or _monitor_is_alive(pid)]


def stop_all() -> tuple[bool, bool]:
    """Kill monitor + server from flow_sdk.server.json. Returns (monitor_killed, server_killed)."""
    from flow_sdk.core.connections.service import service_lifecycle_mutation

    with service_lifecycle_mutation():
        return _stop_all_guarded()


def _stop_all_guarded() -> tuple[bool, bool]:
    """Stop while the caller holds the lifecycle mutation guard."""
    info = _load_info()
    port = info.get("port", DEFAULT_PROD_PORT)
    monitor_killed = False
    server_killed = False

    # FLOWPAD-2112: `flow stop` reaps the backend of the instance FLOW_INSTANCE names. Refuse it
    # ONLY for a worker whose OWN backend that is (stopping it would take down the FlowPad the
    # worker runs inside — the incident); a worker targeting a DIFFERENT instance, and a human in
    # the desktop terminal, are both allowed. "Own backend" = the recorded server_pid is this
    # process's ancestor (override-proof); the worker signal is FLOWPAD_WORKER (worker-spawn only),
    # NOT FLOWPAD_EXECUTION_SCOPE (which the desktop terminal carries too).
    #
    # We check the recorded MONITOR as well as the server, because the stop below kills every
    # monitor FIRST (the monitor is an ancestor of the backend, hence of the worker). Between the
    # monitor spawning a backend and that backend recording its server_pid (up to ~15s; see
    # get_status), server_pid is absent/stale so runs_under(server_pid) is False — but the monitor
    # pid is already in the lock sidecar, so checking it closes that window. Both are recorded reads
    # (no scan); _monitor_pids' full scan still runs only after the gate passes.
    from flow_sdk.core import port_guard  # noqa: PLC0415

    if port_guard.caller_is_worker() and (
        port_guard.runs_under(info.get("server_pid"))
        or port_guard.runs_under(_recorded_monitor_pid(info))
    ):
        from flow_sdk.core.connections.service import FlowServiceError  # noqa: PLC0415

        log.warning("stop_all refused: a worker may not stop the backend/monitor it runs inside")
        raise FlowServiceError(
            "self_protection",
            "a worker may not stop the FlowPad backend it runs inside — run `flow stop` from your own terminal",
        )

    monitor_pids = list(_monitor_pids(info, port))

    # Every monitor first, so none of them restarts the server we kill next.
    for monitor_pid in monitor_pids:
        monitor_killed = kill_process(monitor_pid) or monitor_killed

    server_pid = info.get("server_pid")
    if server_pid and is_process_alive(server_pid, expected_name=_SERVER_CMD_MARKER):
        server_killed = kill_process(server_pid)

    # Clear PIDs from server.json
    from flow_sdk.config import clear_server_info

    clear_server_info()

    return monitor_killed, server_killed


def server_alive() -> bool:
    """Whether this instance's backend is running: its recorded pid, checked by cmdline. No scan, no HTTP."""
    server_pid = _load_info().get("server_pid")
    return bool(server_pid and is_process_alive(server_pid, expected_name=_SERVER_CMD_MARKER))


def get_status() -> dict:
    """Return dict with monitor/server alive booleans, health, PIDs.

    ``server_pid`` is whatever the backend last wrote. Between the monitor
    spawning a backend and that backend's startup hook (up to ~15s) the key is
    absent or stale, so ``flow status`` reports the server as not running for
    that window rather than naming a pid nobody has verified.
    """
    info = _load_info()
    port = info.get("port", DEFAULT_PROD_PORT)
    # Recorded sources first; the process scan only when neither names a live
    # monitor, so the common case never pays for it.
    live_monitor = _recorded_monitor_pid(info) or next(iter(_monitor_pids(info, port)), None)
    server_pid = info.get("server_pid")

    return {
        "port": port,
        "monitor_pid": live_monitor or info.get("monitor_pid"),
        "monitor_alive": live_monitor is not None,
        "server_pid": server_pid,
        "server_alive": bool(server_pid and is_process_alive(server_pid, expected_name=_SERVER_CMD_MARKER)),
        "server_healthy": check_server_health(port),
        "launch_iso_time": info.get("launch_iso_time"),
    }


# ---------------------------------------------------------------------------
# __main__ — allows `python -m flow_sdk.server.launch [port]`
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from flow_sdk.instance_settings.cookie_gate import install_gate_opener

    install_gate_opener()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9007
    try:
        launch_monitor(port)
    except FatalBackendFailure:
        sys.exit(EXIT_FATAL_FAILURE)
    except Exception:
        _setup_logging()
        log.exception("Monitor crashed with unhandled exception")
        raise
