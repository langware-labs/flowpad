"""Pure-SDK version switch: reinstall a pinned ``flowpad`` version and let the
monitor (``flow_sdk.server.launch``) restart the server with the new code.

This is the cross-platform, Electron-independent path behind the version-popover
"Change version" / rollback flow, and behind ``flow upgrade``: both install an
explicit ``flowpad==<version>`` (uv tool or pip, whichever installed it), the same
pin the desktop app writes. ``uv tool upgrade`` cannot move past such a pin.

Restart mechanism: after a successful reinstall we simply exit this server
process. The monitor process (started by ``flow start`` — used by both the CLI
and the desktop app) detects the dead server on its next health check and
relaunches ``python -m flow_sdk.server.run`` from the now-reinstalled
site-packages, so the new version boots.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.schema.data_spec.returned_value_spec import CliResult
from importlib import metadata

from flow_sdk import log_writer
from flow_sdk.utils.semver import string2semver

logger = logging.getLogger(__name__)

PACKAGE = "flowpad"
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE}/json"


def latest_release(timeout: float = 8.0) -> "str | None":
    """The newest ``flowpad`` on PyPI, or ``None`` when PyPI cannot be asked. Never raises.

    A unique query string skips PyPI's CDN edge cache, whose edges disagree for minutes after
    an upload (see ``routes/version.py``)."""
    import httpx  # noqa: PLC0415

    try:
        resp = httpx.get(PYPI_URL, params={"t": time.time_ns()}, timeout=timeout)
        resp.raise_for_status()
        latest = (resp.json().get("info") or {}).get("version")
    except Exception as exc:  # noqa: BLE001 -- offline is an answer, not a crash
        logger.warning("[self-update] PyPI fetch failed: %s", exc)
        return None
    return latest if isinstance(latest, str) else None


def desktop_compat_block(version: str) -> "str | None":
    """Reason a desktop-managed backend must not install *version*, or ``None``.

    The pre-install half of the bidirectional contract (``flow_sdk/utils/compat.py``):
    the desktop's own floor, from the env the Electron shell set on ``flow start``.
    A backend the desktop does not manage (no env) is never constrained, so
    CLI/headless installs stay free. The other direction — *version* requiring a
    newer desktop — needs the target's own metadata and is checked after the
    install by :func:`verify_installed_against_desktop`.
    """
    from flow_sdk.utils import compat  # noqa: PLC0415

    desktop_version, desktop_min_backend = compat.desktop_constraints()
    if desktop_min_backend is None:
        return None
    ok = compat.meets_floor(version, desktop_min_backend)
    if ok is None:
        return (
            f"cannot compare {version!r} with the desktop app's minimum backend "
            f"version {desktop_min_backend!r} — refusing to install it"
        )
    if not ok:
        return (
            f"FlowPad Desktop{f' {desktop_version}' if desktop_version else ''} requires "
            f"Backend {desktop_min_backend} or newer; {version} would be incompatible. "
            "Update the desktop app first, or pick a newer backend version."
        )
    return None


def installed_min_desktop() -> "str | None":
    """``min_desktop_version`` of the flowpad NOW ON DISK.

    Read fresh from the file — after an in-place reinstall the on-disk
    ``flow_sdk/compat.json`` belongs to the NEW release while this process still
    runs the old code, and that new floor is exactly what must be checked.
    Raises ``flow_sdk.utils.compat.CompatError`` on invalid metadata.
    """
    import flow_sdk  # noqa: PLC0415
    from flow_sdk.utils import compat  # noqa: PLC0415

    return compat.backend_min_desktop_version(Path(flow_sdk.__file__).resolve().parent / "compat.json")


def verify_installed_against_desktop() -> "str | None":
    """After an in-place reinstall: ``None`` when the backend now on disk accepts
    the managing desktop, else the human reason it does not (→ roll back).

    No managing desktop (no ``FLOWPAD_DESKTOP_VERSION`` in the env) → ``None``.
    """
    from flow_sdk.utils import compat  # noqa: PLC0415

    desktop_version, _ = compat.desktop_constraints()
    if desktop_version is None:
        return None
    try:
        floor = installed_min_desktop()
    except compat.CompatError as exc:
        return f"the installed backend's compatibility metadata is invalid: {exc}"
    ok = compat.meets_floor(desktop_version, floor)
    if ok is None:
        return (
            f"cannot compare FlowPad Desktop {desktop_version!r} with the installed "
            f"backend's minimum desktop version {floor!r}"
        )
    if not ok:
        return (
            f"the installed backend requires FlowPad Desktop {floor} or newer, "
            f"but Desktop {desktop_version} is running"
        )
    return None


class PairRollback(NamedTuple):
    """An install that left an incompatible pair, and what happened to the previous version."""

    reason: str
    restored: bool
    #: What to run by hand when the automatic restore failed.
    manual_command: str


def rollback_if_incompatible(previous_version: str) -> "PairRollback | None":
    """After an in-place reinstall: ``None`` when the backend now on disk accepts the managing
    desktop; otherwise put *previous_version* back and say why (the one place ``flow upgrade``,
    ``POST /version/install`` and the Windows relay agree on what an incompatible result means)."""
    reason = verify_installed_against_desktop()
    if reason is None:
        return None
    logger.warning("[self-update] the installed release is incompatible with the running desktop: %s -- restoring %s", reason, previous_version)
    # The wheel being restored is the one uv installed before, so it is in uv's cache: try that first. The
    # network may be exactly what failed (an install that died half way is often a dropped connection), and a
    # local/dev build that is not on PyPI can only come back from the cache.
    restore = None
    if build_install_command(previous_version, offline=True) != build_install_command(previous_version):
        restore = reinstall_version(previous_version, offline=True)
    if restore is None or not restore.ok:
        restore = reinstall_version(previous_version)
    manual = " ".join(str(part) for part in build_install_command(previous_version))
    return PairRollback(reason=reason, restored=restore.ok, manual_command=manual)


def is_valid_version(version: str) -> bool:
    # Gate the value before it becomes a `flowpad==<version>` subprocess arg.
    # Uses the same parser that builds the PyPI release list server-side, so any
    # version offered in the picker (incl. pre-release tags like "0.2.41rc1")
    # validates here instead of being rejected by a stricter pattern.
    return string2semver(version) is not None


def is_editable_install() -> bool:
    """True when flowpad runs from a dev/editable checkout rather than an
    installed wheel.

    We must never reinstall a published wheel over a developer's working tree,
    so the install endpoint refuses when this is true. Two signals:

    * ``direct_url.json`` reports ``dir_info.editable`` (``pip install -e .``); and
    * the imported ``flow_sdk`` source does not live under a ``site-packages``
      dir (covers ``uv run`` / a bare source checkout where direct_url is absent).
    """
    try:
        dist = metadata.distribution(PACKAGE)
        raw = dist.read_text("direct_url.json")
        if raw:
            data = json.loads(raw)
            if (data.get("dir_info") or {}).get("editable"):
                return True
    except Exception:
        pass
    try:
        import flow_sdk

        src = os.path.realpath(os.path.dirname(flow_sdk.__file__))
        return "site-packages" not in src and "dist-packages" not in src
    except Exception:
        # Fail safe: if we can't tell, assume editable and refuse to reinstall.
        return True


def detect_install_method() -> str:
    """Return ``"uv"`` if running from a uv-tool venv, else ``"pip"``.

    Mirrors the detection in the ``flow upgrade`` CLI command.
    """
    uv = shutil.which("uv")
    if uv:
        try:
            result = subprocess.run([uv, "tool", "dir"], capture_output=True, text=True, timeout=10)
            if result.returncode == 0 and sys.executable.startswith(result.stdout.strip()):
                return "uv"
        except Exception as exc:
            logger.warning("[self-update] 'uv tool dir' probe failed: %s", exc)
    return "pip"


def build_install_command(version: str, offline: bool = False) -> list[str]:
    """The pinned install. ``offline`` asks uv for its cache only -- how a rollback avoids needing the network
    for a wheel uv already holds. pip has no such mode: there ``offline`` changes nothing."""
    cmd = _build_install_command(version)
    uv = shutil.which("uv")
    if offline and uv and cmd and cmd[0] == uv:
        cmd.append("--offline")
    return cmd


def _build_install_command(version: str) -> list[str]:
    if detect_install_method() == "uv":
        # No ``--force``: a new pin already moves the tool, in place. ``--force`` rebuilds the
        # environment, and its own callers run inside it (``flow upgrade``, the server) -- on
        # Windows the delete of an interpreter in use fails ("Access is denied") halfway and
        # leaves the tool without flowpad. Proven on the Windows VM, both ways.
        return [shutil.which("uv"), "tool", "install", f"{PACKAGE}=={version}"]
    uv = shutil.which("uv")
    if uv and importlib.util.find_spec("pip") is None:
        # A venv uv made has no pip: "python -m pip" fails there, uv installs into it by interpreter.
        return [uv, "pip", "install", "--python", sys.executable, f"{PACKAGE}=={version}"]
    return [sys.executable, "-m", "pip", "install", f"{PACKAGE}=={version}"]


@contextlib.contextmanager
def launchers_set_aside(wait_s: float = 0.0):
    """Yields whether an install may run now: on Windows, with flowpad's launchers (``flow.exe``,
    ``flow-sdk-mcp.exe`` -- in uv's bin dir, or a pip venv's ``Scripts``) moved out of the
    installer's way; elsewhere, always.

    Windows cannot replace a running ``.exe``. uv answers "being used by another process" by
    rolling the tool back -- it deletes the whole environment, which half-fails on the interpreter
    in use and leaves no flowpad; pip stops halfway with flowpad already removed (both proven on
    the Windows VM). A uv launcher that is running cannot
    even be renamed (it holds its own file open), so a launcher that will not move means something
    still runs from it: retried for *wait_s*, then the moved ones go back and this yields False --
    no install, rather than one that destroys the tool. Moved launchers are renamed
    ``<name>.old-<pid>``; uv writes fresh ones; copies left by an earlier run are swept here.
    """
    if sys.platform != "win32":
        yield True
        return
    try:
        if detect_install_method() == "uv":
            run = subprocess.run([shutil.which("uv"), "tool", "dir", "--bin"], capture_output=True, text=True, timeout=10)
            bin_dir = Path(run.stdout.strip())
        else:
            bin_dir = Path(sys.executable).parent  # a pip venv's launchers sit beside its python.exe
        names = sorted(ep.name for ep in metadata.distribution(PACKAGE).entry_points if ep.group == "console_scripts")
    except Exception as exc:  # noqa: BLE001 -- nothing to move aside is an answer: install as before
        logger.warning("[self-update] could not find the tool's launchers: %s", exc)
        yield True
        return
    for stale in bin_dir.glob("*.exe.old-*"):
        with contextlib.suppress(OSError):
            stale.unlink()  # still running -> still locked; a later run sweeps it
    moved: list[tuple[Path, Path]] = []
    pending = [bin_dir / f"{name}.exe" for name in names]
    deadline = time.monotonic() + wait_s
    while True:
        for exe in list(pending):
            aside = exe.with_name(f"{exe.name}.old-{os.getpid()}")
            try:
                exe.rename(aside)
            except FileNotFoundError:
                pending.remove(exe)
                continue
            except OSError:
                continue  # running: try again
            moved.append((exe, aside))
            pending.remove(exe)
        if not pending or time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    if pending:
        logger.warning("[self-update] still running, so not installing: %s", ", ".join(str(p) for p in pending))
    try:
        yield not pending
    finally:
        for exe, aside in moved:
            with contextlib.suppress(OSError):
                if exe.exists():
                    aside.unlink()  # the install wrote a new one; nothing runs from the old one
                else:
                    aside.rename(exe)  # no install, or it wrote no new one: put the old one back


def _wait_for_exit(pids: list[int], timeout: float) -> None:
    """Block until every process in *pids* has exited (Windows), or *timeout* passes."""
    import ctypes  # noqa: PLC0415

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    synchronize = 0x00100000
    for pid in pids:
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if handle:
            kernel32.WaitForSingleObject(handle, int(timeout * 1000))
            kernel32.CloseHandle(handle)


def upgrade_after_exit(version: str, pids: list[int], log: Path) -> int:
    """The Windows half of ``flow upgrade``: install *version* once *pids* (the ``flow.exe`` that
    asked, and its Python) have exited, writing what happened to *log*. Run detached."""
    from flow_sdk import __version__ as previous  # noqa: PLC0415 -- read now: the install below replaces it on disk

    # Loaded now for the same reason: the post-install check runs in THIS process, and a first import after the
    # install would execute the NEW release's compat module. If a later release renamed what the check calls, the
    # detached relay would die with no log and no rollback. The module loaded here reads the new floor from disk.
    importlib.import_module("flow_sdk.utils.compat")

    _wait_for_exit(pids, timeout=60)
    with launchers_set_aside(wait_s=60) as free:
        if not free:
            log.write_text(
                "flow upgrade did not run: a flow command is still running from this install. "
                "Close it and run `flow upgrade` again.\n",
                encoding="utf-8",
            )
            return 1
        result = subprocess.run(build_install_command(version), capture_output=True, text=True)
    tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-15:])
    if result.returncode == 0:
        rolled = rollback_if_incompatible(previous)
        if rolled is not None:
            kept = f"flowpad {previous} was restored." if rolled.restored else f"restoring {previous} failed -- run: {rolled.manual_command}"
            log.write_text(f"{tail}\nflowpad {version} is not compatible with the running desktop: {rolled.reason}; {kept}\n", encoding="utf-8")
            return 1
    verdict = f"flowpad upgraded to {version}." if result.returncode == 0 else f"flow upgrade failed (exit {result.returncode})."
    log.write_text(f"{tail}\n{verdict}\n", encoding="utf-8")
    return result.returncode


def reinstall_version(version: str, timeout: float = 180.0, offline: bool = False) -> "CliResult":
    """Run the pinned reinstall — a ``CliResult``, built the one way every
    process record is (``of_process``), so a timeout is ``timed_out`` rather than
    folded into "failed". Never raises.

    Blocking — call via ``asyncio.to_thread`` from an async route.
    """
    from flow_sdk.schema.data_spec.returned_value_spec import CliResult  # noqa: PLC0415

    cmd = build_install_command(version, offline=offline)
    command = " ".join(str(part) for part in cmd)
    logger.info("[self-update] installing %s==%s via: %s", PACKAGE, version, command)
    started = time.monotonic()
    try:
        with launchers_set_aside(wait_s=10) as free:
            if not free:
                return CliResult.of_process(
                    command, None, "", "A flow command is running from this install; close it and try again."
                )
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        logger.warning("[self-update] reinstall did not finish within %.0fs", timeout)
        return CliResult.of_process(
            command, None, _text(exc.stdout), _text(exc.stderr),
            timed_out=True, duration_s=time.monotonic() - started,
        )
    except Exception as exc:  # noqa: BLE001 — could not start: an answer, not a crash
        logger.warning("[self-update] reinstall failed: %s", exc)
        return CliResult.of_process(command, None, "", str(exc))
    answer = CliResult.of_process(
        command, result.returncode, result.stdout or "", result.stderr or "",
        duration_s=time.monotonic() - started,
    )
    if not answer.ok:
        logger.warning("[self-update] reinstall exit=%d:\n%s", result.returncode, answer.stdout + answer.stderr)
    return answer


def _text(raw) -> str:
    return raw.decode(errors="replace") if isinstance(raw, bytes) else (raw or "")


def schedule_restart(delay: float = 1.0) -> None:
    """Exit this server process after *delay*s so the monitor restarts it.

    The short delay lets the HTTP response flush before the process dies.
    """

    def _exit() -> None:
        time.sleep(delay)
        logger.info("[self-update] exiting for monitor restart")
        log_writer.finish()
        os._exit(0)

    threading.Thread(target=_exit, daemon=True).start()


if __name__ == "__main__":  # python -m flow_sdk.server.self_update upgrade <version> <log> <pid>...
    if len(sys.argv) >= 5 and sys.argv[1] == "upgrade":
        raise SystemExit(upgrade_after_exit(sys.argv[2], [int(p) for p in sys.argv[4:]], Path(sys.argv[3])))
