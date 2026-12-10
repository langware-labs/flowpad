"""Profiles: several accounts on one machine, each in its own instance.

The default profile is the ``prod`` instance, which the desktop app starts and owns. An added
profile is the instance ``prod-<n>``: its own database, login, secrets, sessions and tabs, over the
same project folders (``names.is_profile``). Its fixed port and shown name live in its own instance
dir (``profile.json``); nothing here is machine-wide. Any profile's backend can list, start and stop
the others — they only read each other's files and run the ``flow`` CLI pinned to that instance.
"""

from __future__ import annotations

import errno
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from flow_sdk.instances.atomic import locked, read_json, write_json_atomic
from flow_sdk.profiles.names import DEFAULT_PROFILE, is_profile, profile_number

__all__ = [
    "DEFAULT_PROFILE",
    "ProfileError",
    "add_profile",
    "available",
    "create_profile",
    "enter_profile",
    "is_profile",
    "list_profiles",
    "profile_env",
    "profile_port",
    "remove_profile",
    "rename_profile",
    "sign_in_state",
    "start_profile",
    "stop_added_profiles",
    "stop_profile",
]

PROFILE_FILE = "profile.json"
#: First port of an added profile. 9008/9009 are the dev and test instances', 9017/9027 the audience doors.
PORT_BASE = 9107
PORT_SPAN = 90
#: Never handed to another profile's backend: the parent's secrets key, and the "started by the
#: desktop app" mark (that backend takes its own key through the signed helper).
_PARENT_ONLY_ENV = (
    "SOD_ENC_KEY",
    "FLOWPAD_DESKTOP",
    "FLOWPAD_BOOT_PROGRESS",
    "FLOWPAD_SERVICE_GENERATION",
    # the parent's own account, on a hub that signs in from the environment
    "FLOWPAD_CLOUD_USER_EMAIL",
    "FLOWPAD_CLOUD_USER_PASSWORD",
    "FLOWPAD_CLOUD_API_KEY",
)
#: Test rigs only: the secrets key for the profiles this backend starts, so a rig never writes the OS keychain.
ENV_TEST_PROFILE_SOD_KEY = "FLOWPAD_TEST_PROFILE_SOD_ENC_KEY"


class ProfileError(Exception):
    """A profile request that cannot be done; ``code`` is stable, the message is for the person."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _settings():
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings()


def _dir(instance: str) -> Path:
    if not is_profile(instance):
        raise ProfileError("not_a_profile", f"{instance!r} is not a profile")
    return _settings().instances_root / instance


def _instances() -> list[str]:
    """The default profile, then every added one that was created here, in order."""
    root = _settings().instances_root
    added = sorted(
        (n, p.name)
        for p in (root.iterdir() if root.is_dir() else [])
        if (n := profile_number(p.name)) and n > 1 and (p / PROFILE_FILE).is_file()
    )
    return [DEFAULT_PROFILE, *(name for _, name in added)]


def _profile_data(instance: str) -> dict:
    """``instance``'s ``profile.json``: ``port``, ``name``, and ``pending`` while "Add profile" has
    created it and nobody signed in yet (not a profile to show until then)."""
    return read_json(_profile_path(instance))


def _profile_path(instance: str) -> Path:
    return _dir(instance) / PROFILE_FILE


def available() -> bool:
    """Profiles exist on a person's own machine: not on a box the hub runs, not on another kind of instance."""
    from flow_sdk.instance_settings.runtime import get_assigned_compute_node, own_sandbox_id  # noqa: PLC0415

    return is_profile(_settings().instance_name) and not (own_sandbox_id() or get_assigned_compute_node())


def profile_port(instance: str, data: dict | None = None) -> int:
    """The port ``instance`` listens on: its ``profile.json``, or the default profile's own port."""
    port = (_profile_data(instance) if data is None else data).get("port")
    if isinstance(port, int):
        return port
    if instance != DEFAULT_PROFILE:
        raise ProfileError("no_port", f"profile {instance!r} has no port")
    settings = _settings()
    if settings.instance_name == DEFAULT_PROFILE:
        return settings.port
    recorded = _server_info(DEFAULT_PROFILE).get("port")
    from flow_sdk.instance_settings.base_settings import DEFAULT_PROD_PORT  # noqa: PLC0415

    return recorded if isinstance(recorded, int) else DEFAULT_PROD_PORT


def _server_info(instance: str) -> dict:
    return read_json(_dir(instance) / "server.json")


def _live_pid(info: dict, kind: str) -> int | None:
    """The ``<kind>_pid`` a ``server.json`` records, when it is still that same process."""
    import psutil  # noqa: PLC0415

    try:
        pid, created = info[f"{kind}_pid"], info.get(f"{kind}_create_time")
        if created is None or abs(psutil.Process(pid).create_time() - float(created)) < 1.0:
            return pid
    except (psutil.Error, KeyError, TypeError, ValueError):
        pass
    return None


def _is_running(instance: str) -> bool:
    return _live_pid(_server_info(instance), "server") is not None


def _holds_port(instance: str, port: int) -> bool:
    """One of ``instance``'s own processes listens on ``port``: its server, or the one its monitor
    is bringing up right now (after a crash ``server.json`` still names the dead one for a moment)."""
    from flow_sdk.core.app_ports import listening_under  # noqa: PLC0415

    info = _server_info(instance)
    return any((pid := _live_pid(info, kind)) and port in listening_under(pid) for kind in ("server", "monitor"))


def _monitor_alive(instance: str) -> bool:
    """``instance``'s monitor is up: it restarts a server that died, so nobody else should."""
    return _live_pid(_server_info(instance), "monitor") is not None


def _serves(instance: str, port: int) -> bool:
    """``instance``'s own backend is the one listening on ``port`` and it answers.

    Both halves matter: a port that answers may belong to another program that took it first."""
    return _is_running(instance) and _holds_port(instance, port) and _answers(port)


def _taken_by_another(instance: str, port: int) -> bool:
    return not _port_is_free(port) and not _holds_port(instance, port)


def _principal(instance: str) -> dict:
    """The account signed in to ``instance``; empty while nobody is."""
    from flow_sdk.cli.app_config import PRINCIPAL_KEY, USER_KEY, as_principal  # noqa: PLC0415

    config = read_json(_dir(instance) / "config.json")
    return as_principal(config.get(PRINCIPAL_KEY) or config.get(USER_KEY)) or {}


def list_profiles() -> list[dict[str, Any]]:
    """Every profile on this machine, the default one first."""
    current = _settings().instance_name
    out = []
    for instance in _instances():
        data = _profile_data(instance)
        if data.get("pending"):
            continue
        who = _principal(instance)
        email = who.get("email")
        out.append(
            {
                "instance": instance,
                "name": data.get("name") or email or who.get("name"),
                "email": email,
                "principal_id": str(who["id"]) if who.get("id") else None,
                "port": profile_port(instance, data),
                "running": _is_running(instance),
                "current": instance == current,
                "default": instance == DEFAULT_PROFILE,
            }
        )
    return out


def create_profile() -> str:
    """Make the next empty profile — its instance dir and its fixed port — and answer its instance name.
    It stays pending (unlisted) until ``sign_in_state`` sees a new account in it; a pending one left
    behind by an abandoned sign-in is removed first."""
    root = _settings().instances_root
    root.mkdir(parents=True, exist_ok=True)
    for name in _instances()[1:]:
        if _profile_data(name).get("pending"):
            remove_profile(name)
    with locked(root / ".profiles.lock"):
        taken_numbers = {profile_number(p.name) for p in root.iterdir() if is_profile(p.name)}
        number = next(n for n in range(2, 10_000) if n not in taken_numbers)
        instance = f"{DEFAULT_PROFILE}-{number}"
        port = _free_port()
        (root / instance).mkdir()
        write_json_atomic(root / instance / PROFILE_FILE, {"port": port, "name": None, "pending": True})
    return instance


def _port_is_free(port: int) -> bool:
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                if os.name != "nt":
                    # Only a live listener counts: without this, the closed connections of a backend
                    # that just stopped keep its own port "busy" for a while and the profile moves.
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return False
    return True


def _free_port() -> int:
    """The first port of the band that no profile holds and nothing else on this machine listens on."""
    held = {_profile_data(name).get("port") for name in _instances()[1:]}
    for port in range(PORT_BASE, PORT_BASE + PORT_SPAN):
        if port not in held and _port_is_free(port):
            return port
    raise ProfileError("no_free_port", "No free port for another profile on this machine")


def _answers(port: int) -> bool:
    """Something speaks HTTP on ``port`` (a gated backend answers 403 to a caller without its token)."""
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health/status", timeout=2.0).close()  # noqa: S310
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False
    return True


def sign_in_state(instance: str) -> dict[str, Any]:
    """Where "Add profile" stands for the pending ``instance``: ``waiting`` for the sign-in, ``ready``
    (a new account — it is a profile now), or ``duplicate`` (that account already has the profile
    ``existing``; the new one is removed)."""
    path = _profile_path(instance)
    data = read_json(path)
    if not data:
        raise ProfileError("not_found", f"No profile {instance!r}")
    who = _principal(instance)
    if not who.get("id"):
        return {"status": "waiting", "instance": instance}
    if data.get("pending"):
        existing = next((p for p in list_profiles() if p["principal_id"] == str(who["id"])), None)
        if existing:
            remove_profile(instance)
            return {"status": "duplicate", "existing": existing["instance"], "email": who.get("email")}
        write_json_atomic(path, {k: v for k, v in data.items() if k != "pending"})
    return {"status": "ready", "instance": instance}


def rename_profile(instance: str, name: str) -> None:
    """Set the shown name; empty goes back to the account's email."""
    path = _profile_path(instance)
    data = read_json(path)
    if instance != DEFAULT_PROFILE and not data:
        raise ProfileError("not_found", f"No profile {instance!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, {**data, "name": (name or "").strip()[:80] or None})


def profile_env(instance: str) -> dict[str, str]:
    """The environment of ``instance``'s backend and CLI, built from this process's own."""
    from flow_sdk.utils.environment import without_worker_signal  # noqa: PLC0415

    env = without_worker_signal()
    for key in _PARENT_ONLY_ENV:
        env.pop(key, None)
    env.update(
        {
            "FLOW_INSTANCE": instance,
            "LOCAL_SERVER_PORT": str(profile_port(instance)),
            "FLOWPAD_NO_BROWSER": "1",
            "MINIHUB_RELOAD": "false",
        }
    )
    if test_key := env.get(ENV_TEST_PROFILE_SOD_KEY):
        env["SOD_ENC_KEY"] = test_key
    return env


def _flow(instance: str, *args: str, timeout: float) -> subprocess.CompletedProcess:
    """Run the ``flow`` CLI pinned to ``instance`` — the same start and stop a person would run."""
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", "from flow_sdk.cli import cli_main; cli_main()", *args],
        env=profile_env(instance),
        cwd=str(Path.home()),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def start_profile(instance: str) -> None:
    """Bring ``instance``'s backend up (migrations, monitor, server) and wait until it answers."""
    if instance == DEFAULT_PROFILE:
        raise ProfileError("default_profile", "The default profile is started by the app")
    if _serves(instance, profile_port(instance)):
        return
    # One start at a time per profile: several windows may ask for the same one at once.
    with locked(_dir(instance) / ".start.lock"):
        _start_locked(instance)


def _start_locked(instance: str) -> None:
    path = _profile_path(instance)
    port = profile_port(instance)
    if _serves(instance, port):
        return
    result = None
    for _attempt in range(2):
        if _taken_by_another(instance, port):
            # Another program holds the port (taken while this profile was down, or in the moment
            # between choosing it and binding it): move, rather than fail forever. Under the family
            # lock, so two profiles moving at once never pick the same port.
            with locked(_settings().instances_root / ".profiles.lock"):
                port = _free_port()
                write_json_atomic(path, {**read_json(path), "port": port})
        # A live monitor is already bringing a crashed server back; a second start would race it.
        if not _monitor_alive(instance):
            result = _flow(instance, "start", "service", timeout=600)
        deadline = time.monotonic() + 60.0
        while (result is None or result.returncode == 0) and time.monotonic() < deadline:
            if _serves(instance, port):
                return
            if _taken_by_another(instance, port):
                break  # lost the port to someone else: no point waiting
            time.sleep(0.25)
        _flow(instance, "stop", timeout=60)
    tail = ((result.stderr or result.stdout) if result else "").strip()[-600:]
    raise ProfileError("start_failed", f"Profile {instance!r} did not start. {tail}")


def stop_profile(instance: str) -> None:
    if instance == DEFAULT_PROFILE:
        raise ProfileError("default_profile", "The default profile is stopped by the app")
    if (_dir(instance) / "server.json").exists():
        _flow(instance, "stop", timeout=60)


def stop_added_profiles() -> None:
    """Stop every added profile that is up; the default profile calls this when it is stopped."""
    for instance in _instances()[1:]:
        if _is_running(instance):
            stop_profile(instance)


def remove_profile(instance: str) -> None:
    """Stop ``instance`` and delete its own instance dir. Projects are not in it and stay."""
    if instance == DEFAULT_PROFILE:
        raise ProfileError("default_profile", "The default profile cannot be removed")
    if instance == _settings().instance_name:
        raise ProfileError("current_profile", "Switch to another profile before removing this one")
    path = _dir(instance)
    if not (path / PROFILE_FILE).is_file():
        raise ProfileError("not_found", f"No profile {instance!r}")
    stop_profile(instance)
    shutil.rmtree(path, ignore_errors=True)


def add_profile() -> dict[str, Any]:
    """ "Add profile": a new empty profile, started, with its sign-in open in the browser. A profile
    that cannot get that far is removed again."""
    instance = create_profile()
    try:
        start_profile(instance)
        _start_sign_in(instance)
    except Exception:
        remove_profile(instance)
        raise
    return {"instance": instance, "status": "waiting"}


def _start_sign_in(instance: str) -> None:
    """Ask the new profile's own backend to open its sign-in, asking for a different account."""
    import httpx  # noqa: PLC0415

    from flow_sdk.instance_settings.cookie_gate import _HEADER_NAME  # noqa: PLC0415

    token = _gate_token(instance)
    try:
        response = httpx.post(
            f"http://127.0.0.1:{profile_port(instance)}/api/v1/cloud/login",
            params={"fresh_account": "true"},
            headers={_HEADER_NAME: token} if token else {},
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        raise ProfileError("sign_in_failed", f"The new profile could not start its sign-in: {exc}") from exc
    if response.status_code >= 400:
        raise ProfileError("sign_in_failed", f"The new profile could not start its sign-in: {response.text[:300]}")


def enter_profile(instance: str) -> dict[str, Any]:
    """Start ``instance`` if it is down and answer the URL that opens it in a window (through its gate)."""
    from flow_sdk.instance_settings.cookie_gate import _QUERY_NAME  # noqa: PLC0415
    from flow_sdk.server.grants import GATE_PATH  # noqa: PLC0415

    if instance != DEFAULT_PROFILE:
        start_profile(instance)
    token = _gate_token(instance)
    query = urlencode({**({_QUERY_NAME: token} if token else {}), "next": "/"})
    return {"instance": instance, "url": f"http://localhost:{profile_port(instance)}{GATE_PATH}?{query}"}


def _gate_token(instance: str) -> str | None:
    """``instance``'s cookie-gate token (its backend writes it on first use)."""
    from flow_sdk.instance_settings.cookie_gate import _TOKEN_FILENAME  # noqa: PLC0415

    try:
        return (_dir(instance) / _TOKEN_FILENAME).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None
