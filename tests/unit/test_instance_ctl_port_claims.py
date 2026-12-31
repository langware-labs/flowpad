"""scripts/instance_ctl.sh never hands out, or kills, a port another instance's registry records.

2026-10-01: two launches overlapped — qc-2 was still booting (registered :6006, not yet
listening) when qc-3 picked :6006 too, because the picker only asked "is anything listening".
`kill qc-3` then TERMed the listener on :6006 by its port fallback, which was qc-2's backend.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "instance_ctl.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None or shutil.which("lsof") is None,
    reason="instance_ctl.sh is a bash script that reads listeners with lsof",
)


def _register(flow_home: Path, name: str, **fields) -> None:
    d = flow_home / "instances" / name
    d.mkdir(parents=True)
    (d / "launcher.json").write_text(json.dumps({"name": name, **fields}, indent=2))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _functions_then(flow_home: Path, snippet: str) -> str:
    """Run ``snippet`` with the script's functions loaded but ``main`` not called."""
    body = SCRIPT.read_text().rsplit('main "$@"', 1)[0]
    out = subprocess.run(
        ["bash", "-c", body + "\n" + snippet],
        env={**os.environ, "FLOW_HOME": str(flow_home)},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_a_port_a_booting_sibling_registered_is_not_handed_out(tmp_path):
    # qc-2 registered 6006 and is not listening yet; qc-3 prefers 6006.
    _register(tmp_path, "qc-2", backend_port=6006, frontend_port=5010)
    picked = _functions_then(tmp_path, "find_free_port 6000 6006 qc-3")
    assert picked != "6006"
    # Its OWN registry never blocks a relaunch onto the same port.
    assert _functions_then(tmp_path, "port_claimed_by_other 6006 qc-2 && echo claimed || echo free") == "free"


@pytest.mark.long  # ~1.1s: cmd_kill waits 1s between TERM and its port fallback
def test_killing_one_instance_spares_a_sibling_listening_on_a_port_it_also_recorded(tmp_path):
    port = _free_port()
    sibling = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.05)
        _register(tmp_path, "sibling", backend_port=port, backend_pid=sibling.pid)
        _register(tmp_path, "ghost", backend_port=port, backend_pid=999999)

        out = subprocess.run(
            ["bash", str(SCRIPT), "kill", "ghost", "--keep-env"],
            env={**os.environ, "FLOW_HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert out.returncode == 0, out.stderr
        assert sibling.poll() is None, "kill ghost took down the sibling listening on the shared port"
        assert "belongs to another instance" in out.stderr
    finally:
        sibling.terminate()
        sibling.wait(timeout=5)


def _kill_instance(flow_home: Path, name: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), "kill", name, "--keep-env"],
        env={**os.environ, "FLOW_HOME": str(flow_home)},
        capture_output=True,
        text=True,
        timeout=20,
    )


# A backend as its singleton lock sees it: holds server.lock, names itself in server.pid, ignores TERM.
LOCK_HOLDER = (
    "import os, signal, sys, time\n"
    "from pathlib import Path\n"
    "from filelock import FileLock\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "inst = Path(sys.argv[1])\n"
    "lock = FileLock(str(inst / 'server.lock'), timeout=0)\n"
    "lock.acquire()\n"
    "(inst / 'server.pid').write_text(str(os.getpid()))\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.mark.long  # ~5s: cmd_kill gives TERM a grace window before escalating to KILL
def test_kill_waits_for_and_reaps_stubborn_backend_before_returning(tmp_path):
    """`kill` returns only once its recorded PIDs are gone (KILL after the grace window), freeing the lock."""
    stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); sys.stdout.write('ready\\n'); sys.stdout.flush(); time.sleep(60)",
        ],
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert stubborn.stdout is not None and stubborn.stdout.readline().strip() == "ready"
        _register(tmp_path, "stubborn", backend_port=_free_port(), backend_pid=stubborn.pid)
        out = _kill_instance(tmp_path, "stubborn")
        assert out.returncode == 0, out.stderr
        # Must already be dead by the time `kill` returns (give waitpid a tiny slice to reap zombie).
        assert stubborn.wait(timeout=1) is not None
    finally:
        if stubborn.poll() is None:
            stubborn.kill()
            stubborn.wait(timeout=5)


@pytest.mark.long  # ~5s: the holder ignores TERM, so kill waits out the grace window and escalates
def test_kill_reaps_the_lock_holder_the_registry_does_not_record(tmp_path):
    """On macOS backend_pid is only the `uv` wrapper: `kill` must reap the lock holder named in server.pid."""
    _register(tmp_path, "orphan", backend_port=_free_port(), backend_pid=999999)
    holder = subprocess.Popen(
        [sys.executable, "-c", LOCK_HOLDER, str(tmp_path / "instances" / "orphan")],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "ready"
        out = _kill_instance(tmp_path, "orphan")
        assert out.returncode == 0, out.stderr
        assert holder.wait(timeout=1) is not None
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)


@pytest.mark.long  # ~1.1s: cmd_kill waits 1s between TERM and its port fallback
def test_kill_spares_a_live_process_a_stale_server_pid_names(tmp_path):
    """A stale server.pid can name a reused pid; without server.lock open it is not ours to kill."""
    _register(tmp_path, "stale", backend_port=_free_port(), backend_pid=999999)
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (tmp_path / "instances" / "stale" / "server.pid").write_text(str(bystander.pid))
        out = _kill_instance(tmp_path, "stale")
        assert out.returncode == 0, out.stderr
        assert bystander.poll() is None, "kill took down a process only a stale server.pid named"
    finally:
        bystander.kill()
        bystander.wait(timeout=5)


# `launch` with everything outside the script stubbed: what it would spawn goes to $FLOW_HOME/spawned.
LAUNCH_STUBS = """
REPO_ROOT="$FLOW_HOME"; FLOWPAD_INSTANCE_SKIP_GC=1
require_uv() { :; }; require_npm() { :; }; curl() { :; }
cmd_kill() { rm -f "$(registry "$1")"; }
spawn_detached() { shift; echo "$*" >> "$FLOW_HOME/spawned"; echo 999999; }
"""


def test_a_plain_relaunch_keeps_the_production_ui(tmp_path):
    stubs = LAUNCH_STUBS + "build_prod_ui() { :; }\n"
    _functions_then(tmp_path, stubs + "cmd_launch ui-7 --prod-ui; rm $FLOW_HOME/spawned; cmd_launch ui-7")
    spawned = (tmp_path / "spawned").read_text()
    assert "vite.js preview --mode 'ui-7'" in spawned
    assert "vite.js --mode" not in spawned


def test_a_failed_ui_build_starts_nothing_and_names_its_log(tmp_path):
    # There is no ui/ folder under REPO_ROOT, so the build itself fails.
    out = _functions_then(tmp_path, LAUNCH_STUBS + "(cmd_launch ui-7 --prod-ui) 2>&1 || echo refused")
    assert out.endswith("refused")
    assert "launcher-ui-build.log" in out
    assert not (tmp_path / "spawned").exists()
    assert not (tmp_path / "instances" / "ui-7" / "launcher.json").exists()
