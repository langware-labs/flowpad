"""``flow git ...`` — plain git to the Flowpad hub, signed in with your Flowpad login.

    flow git setup    — install the hub credential helper in ~/.gitconfig, then check it (exit 1 if it fails)
    flow git clear    — remove it (plain git goes back to the OS sign-in)
    flow git status   — is it installed, are you signed in, does the current repo's hub remote answer

The helper prints the live hub key when git asks and stores nothing (``flow_sdk.utils.flowpad_git``).
"""
from __future__ import annotations

import os
import subprocess

import typer

from flow_sdk.cli.commands._common import fail, ok
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode

git_app = typer.Typer(
    name="git",
    help="Plain git to the Flowpad hub with your Flowpad sign-in: setup, status.",
    add_completion=False,
    no_args_is_help=True,
)


def _hub_remote_check(origin: str) -> bool | None:
    """``git ls-remote`` on the current repo's first hub remote, with no prompt; None when there is none."""
    from flow_sdk.utils.git_usable import git_usable

    if not git_usable():
        return None
    remotes = subprocess.run(["git", "remote", "-v"], capture_output=True, text=True, check=False)
    url = next((p.split()[1] for p in remotes.stdout.splitlines() if len(p.split()) > 1 and p.split()[1].startswith(origin)), None)
    if not url:
        return None
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    done = subprocess.run(["git", "ls-remote", url, "HEAD"], capture_output=True, text=True, env=env, timeout=60, check=False)
    return done.returncode == 0


def _state() -> dict:
    from flow_sdk.utils.flowpad_git import get_flowpad_credentials, hub_git_origin, is_flowpad_git_configured

    origin = hub_git_origin()
    return {"hub": origin, "configured": is_flowpad_git_configured(), "signed_in": bool(get_flowpad_credentials()),
            "remote_ok": _hub_remote_check(origin) if origin else None}


@git_app.command("setup")
def setup() -> None:
    """Install the hub credential helper (idempotent), then check it."""
    from flow_sdk.utils.flowpad_git import configure_flowpad_git, hub_git_origin

    if not hub_git_origin():
        fail(ExitCode.NOT_APPLICABLE, "NO_HUB", "no Flowpad hub here (Local mode): nothing to sign in to")
    if not configure_flowpad_git():
        fail(ExitCode.NOT_YET, "NOT_CONFIGURED", "could not write ~/.gitconfig (is git installed?)")
    state = _state()
    if not state["signed_in"]:
        fail(ExitCode.NOT_YET, "SIGNED_OUT", "installed, but you are signed out of Flowpad: sign in, then git works", state)
    if state["remote_ok"] is False:
        fail(ExitCode.NOT_YET, "REMOTE_REFUSED", "installed and signed in, but the hub refused this repo", state)
    ok(state)


@git_app.command("status")
def status() -> None:
    """Installed? Signed in? Does this repo's hub remote answer?"""
    ok(_state())


@git_app.command("clear")
def clear() -> None:
    """Remove the hub credential helper from ~/.gitconfig."""
    from flow_sdk.utils.flowpad_git import clear_flowpad_git

    if not clear_flowpad_git():
        fail(ExitCode.NOT_YET, "NOT_CLEARED", "could not remove the helper from ~/.gitconfig")
    ok({"configured": False})
