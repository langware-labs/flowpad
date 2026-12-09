"""Plain ``git`` to the Flowpad hub: a credential helper that answers with the live sign-in.

Flowpad's own git calls carry the hub key per process (``hub_git_auth``). Git run anywhere else —
a terminal, an agent's shell — has no credential for the hub and falls back to the OS manager
(Git Credential Manager on Windows: a sign-in popup, or ``could not read Username``). This module
installs, in ``~/.gitconfig`` and for the hub origin only, a helper that runs Flowpad's own Python
and prints the current hub key. Nothing is stored: signed out = no answer.

    [credential "https://app.flowpad.ai"]
        helper =                                   # resets GCM / osxkeychain for this host only
        helper = !"<python>" -m flow_sdk.utils.flowpad_git

The hub takes HTTP Basic with an API key as the password, so any git version works. A password
sign-in holds a session token instead, which the hub takes as Bearer only: git >= 2.46 carries it.
"""

from __future__ import annotations

import functools
import os
import subprocess
import sys
from urllib.parse import urlsplit

from flow_sdk.utils.git_usable import git_usable

USERNAME = "flowpad"
#: What git (>= 2.46) sends when it can carry a non-Basic credential, and what a helper echoes to use one.
AUTHTYPE = "capability[]=authtype"


def _is_session_token(credential: str) -> bool:
    """A password sign-in holds a JWT, not an API key. The hub takes it as Bearer only."""
    return credential.startswith("eyJ") and credential.count(".") == 2


def get_flowpad_credentials() -> dict[str, str] | None:
    """The live hub sign-in as git credentials, or None when signed out."""
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415

    key = resolve_hub_api_key(require_live=True)
    return {"username": USERNAME, "password": key} if key else None


#: The first git whose credential helpers can hand over a non-Basic credential (``authtype``).
BEARER_GIT = (2, 46)


@functools.lru_cache(maxsize=1)
def _git_version() -> tuple[int, int] | None:
    """``(major, minor)`` of the git on PATH; None when it cannot be read. Looked up at most once."""
    if not git_usable():
        return None
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30, check=False).stdout
        major, minor = out.split()[2].split(".")[:2]
        return int(major), int(minor)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def git_sign_in_blocker() -> str | None:
    """Why plain git cannot carry the live sign-in, or None when it can (or there is no sign-in).

    A password sign-in is a session token, which the hub takes as Bearer only; a git older than
    2.46 cannot send one, so the helper answers it nothing and plain git asks for a username."""
    creds = get_flowpad_credentials()
    if not creds or not _is_session_token(creds["password"]):
        return None
    version = _git_version()
    if version is None or version >= BEARER_GIT:
        return None
    return (
        f"git {version[0]}.{version[1]} cannot carry this sign-in: update git to "
        f"{BEARER_GIT[0]}.{BEARER_GIT[1]} or newer"
    )


def hub_git_origin() -> str | None:
    """``scheme://host[:port]`` of the hub's git repos; None when there is no hub (Local mode)."""
    from flow_sdk.cloud_client.transport.hub_http import hub_graph_url  # noqa: PLC0415

    base = hub_graph_url("git_repo")
    if not base:
        return None
    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def helper_command() -> str:
    """The helper line: this Python by absolute path (no PATH needed, Windows included)."""
    python = sys.executable.replace("\\", "/")
    instance = os.environ.get("FLOW_INSTANCE", "").strip()
    return f'!"{python}" -m flow_sdk.utils.flowpad_git' + (f" --instance {instance}" if instance else "")


def _git_config(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "config", "--global", *args], capture_output=True, text=True, timeout=30, check=False)


def _usable_origin() -> str | None:
    origin = hub_git_origin()
    return origin if origin and git_usable() else None


def _is_configured(origin: str) -> bool:
    got = _git_config("--get-all", f"credential.{origin}.helper")
    return got.returncode == 0 and got.stdout.split("\n")[:-1] == ["", helper_command()]


def is_flowpad_git_configured() -> bool:
    """True when ``~/.gitconfig`` holds exactly the reset + this Flowpad's helper for the hub."""
    origin = _usable_origin()
    return bool(origin) and _is_configured(origin)


def configure_flowpad_git() -> bool:
    """Write the helper for the hub origin (idempotent). Touches only that host's keys."""
    origin = _usable_origin()
    if not origin:
        return False
    if _is_configured(origin):
        return True
    key = f"credential.{origin}.helper"
    _git_config("--unset-all", f"credential.{origin}.provider")  # left by GCM's sign-in popup
    _git_config("--replace-all", key, "")
    _git_config("--add", key, helper_command())
    return _is_configured(origin)


def clear_flowpad_git() -> bool:
    """Remove the helper for the hub origin; plain git is back to the OS manager. True when gone."""
    origin = _usable_origin()
    return bool(origin) and _git_config("--unset-all", f"credential.{origin}.helper").returncode in (0, 5)


def ensure_flowpad_git() -> None:
    """Best effort, for sign-in: never raises."""
    try:
        configure_flowpad_git()
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str]) -> int:
    """The git credential-helper protocol: ``get`` answers, ``store``/``erase`` do nothing."""
    if "--instance" in argv:
        i = argv.index("--instance")
        if i + 1 < len(argv):
            os.environ["FLOW_INSTANCE"] = argv[i + 1]
        argv = argv[:i] + argv[i + 2 :]
    if not argv or argv[-1] != "get":
        return 0
    request = sys.stdin.read().splitlines()  # the config scopes the host; only git's capabilities matter here
    creds = None
    try:
        creds = get_flowpad_credentials()
    except Exception:  # noqa: BLE001 — signed out or unreadable store: no answer, git reports it
        creds = None
    if not creds:
        return 0
    if not _is_session_token(creds["password"]):
        sys.stdout.write(f"username={creds['username']}\npassword={creds['password']}\n")
    elif AUTHTYPE in request:
        sys.stdout.write(f"{AUTHTYPE}\nauthtype=Bearer\ncredential={creds['password']}\n")
    # else: a git too old to send Bearer (< 2.46). No answer beats a Basic password the hub refuses.
    return 0


if __name__ == "__main__":
    import logging

    logging.disable(logging.CRITICAL)  # git reads stdout; keep it clean
    sys.exit(main(sys.argv[1:]))
