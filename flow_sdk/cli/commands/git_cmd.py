"""``flow git ...`` — plain git to the Flowpad hub, signed in with your Flowpad login.

    flow git setup    — install the hub credential helper in ~/.gitconfig, then check it (exit 1 if it fails)
    flow git clear    — remove it (plain git goes back to the OS sign-in)
    flow git status   — is it installed, are you signed in (quick: no network)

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
    urls = (parts[1] for parts in map(str.split, remotes.stdout.splitlines()) if len(parts) > 1)
    url = next((u for u in urls if u.startswith(origin)), None)
    if not url:
        return None
    from flow_sdk.utils.git_folder import NO_PROMPT_ENV

    env = {**os.environ, **NO_PROMPT_ENV}
    done = subprocess.run(["git", "ls-remote", url, "HEAD"], capture_output=True, text=True, env=env, timeout=60, check=False)
    return done.returncode == 0


def _state(check_remote: bool = False) -> dict:
    from flow_sdk.utils.flowpad_git import (
        get_flowpad_credentials,
        git_sign_in_blocker,
        hub_git_origin,
        is_flowpad_git_configured,
    )

    origin = hub_git_origin()
    state = {"hub": origin, "configured": is_flowpad_git_configured(), "signed_in": bool(get_flowpad_credentials())}
    if blocker := git_sign_in_blocker():
        state["blocker"] = blocker  # signed in to Flowpad, yet plain git cannot use that sign-in
    if check_remote:
        state["remote_ok"] = _hub_remote_check(origin) if origin else None
    return state


@git_app.command("setup")
def setup() -> None:
    """Install the hub credential helper (idempotent), then check it."""
    from flow_sdk.utils.flowpad_git import configure_flowpad_git, hub_git_origin

    if not hub_git_origin():
        fail(ExitCode.NOT_APPLICABLE, "NO_HUB", "no Flowpad hub here (Local mode): nothing to sign in to")
    if not configure_flowpad_git():
        fail(ExitCode.NOT_YET, "NOT_CONFIGURED", "could not write ~/.gitconfig (is git installed?)")
    state = _state(check_remote=True)
    if not state["signed_in"]:
        fail(ExitCode.NOT_YET, "SIGNED_OUT", "installed, but you are signed out of Flowpad: sign in, then git works", state)
    if state.get("blocker"):
        fail(ExitCode.NOT_YET, "GIT_TOO_OLD", f"installed and signed in, but {state['blocker']}", state)
    if state.get("remote_ok") is False:
        fail(ExitCode.NOT_YET, "REMOTE_REFUSED", "installed and signed in, but the hub refused this repo", state)
    ok(state)


@git_app.command("status")
def status() -> None:
    """Installed? Signed in? (No network: `setup` also asks the hub.)"""
    ok(_state())


@git_app.command("clear")
def clear() -> None:
    """Remove the hub credential helper from ~/.gitconfig."""
    from flow_sdk.utils.flowpad_git import clear_flowpad_git

    if not clear_flowpad_git():
        fail(ExitCode.NOT_YET, "NOT_CLEARED", "could not remove the helper from ~/.gitconfig")
    ok({"configured": False})
