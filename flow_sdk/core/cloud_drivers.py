"""Cloud drivers — the command line of a cloud provider (``agentic-assets/cloud_driver/<name>/``).

Self-contained in its asset folder: ``cloud_driver.json`` (the :class:`CloudDriverSpec`). Shipped
folders only. Nothing here knows a provider by name; it reads the folder and runs its commands.

    spec = get("gcp")
    access = await access_of("gcp")              # signed_in / signed_out / not_installed, and who
    access = await change_access("gcp", AccessChange.LOGIN)
    await change_access("gcp", AccessChange.CANCEL)        # stop a login that waits for the person
    last_access("gcp")                                     # the last answer; runs nothing

The sign-in is the MACHINE's: a logout signs out every terminal. It is also the one the cloud's vaults are read with
(a secret manager whose ``cloud_provider`` is this driver): both change together (``secrets.access``). An answer that
differs from the last one says :data:`CHANGED_TAG`, so every open window shows it, whichever one signed in. Commands run the way a secret
manager's do (``secrets.managers``): split into arguments, no shell, output never read —
``status`` may print a token. Only ``account`` is read, and only its first line.

A driver whose login can be pointed at a browser (``browser_env``) may be LINKED to one of this
machine's browsers (:func:`link_browser`, kept per machine): its login then opens the provider's
page in that browser (:func:`browser_drivers.opener_env`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Optional

from flow_sdk.core.pending_change import PendingChanges
from flow_sdk.schema.data_spec.cloud_driver_spec import CloudAccess, CloudAccessSpec, CloudBrowserSpec, CloudDriverSpec

logger = logging.getLogger(__name__)

#: The browser each driver's login opens in, per machine: ``{driver: browser id}``.
PREF_BROWSER = "preferences.cloud.browser"
#: A command line was signed in or out here, or its login linked to a browser: read its access again.
CHANGED_TAG = "cloud_driver.changed"
SHIPPED_ROOT = Path(__file__).resolve().parents[1] / "system_projects" / "flowpad_assistant" / "agentic-assets" / "cloud_driver"


class AccessChange(StrEnum):
    """What a person asks of a cloud command line's sign-in."""

    LOGIN = "login"
    LOGOUT = "logout"
    #: Stop asking the person: the login that runs is given up.
    CANCEL = "cancel"


#: ``{driver: its last answer}``, in this process.
_last: dict[str, CloudAccessSpec] = {}
#: ``{driver: why its last login did not work}``, until the next one or a sign-in.
_failed: dict[str, str] = {}
#: The login that runs for a driver: the person is being asked.
_logins = PendingChanges()


class UnknownCloudDriver(KeyError):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name

    def __str__(self) -> str:  # KeyError would repr the message
        return f"no cloud driver {self.name!r}; known: {', '.join(sorted(_registry())) or 'none'}"


@lru_cache(maxsize=1)
def _registry() -> dict[str, CloudDriverSpec]:
    found: dict[str, CloudDriverSpec] = {}
    if not SHIPPED_ROOT.is_dir():
        return found
    for folder in sorted(p for p in SHIPPED_ROOT.iterdir() if (p / CloudDriverSpec.main_file).is_file()):
        try:
            spec = CloudDriverSpec.model_validate(json.loads((folder / CloudDriverSpec.main_file).read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            logger.warning("[cloud] cloud driver %s did not load: %s", folder.name, exc)
            continue
        if spec.name != folder.name:
            logger.warning("[cloud] %s names %r; the folder is %r", folder, spec.name, folder.name)
            continue
        found[spec.name] = spec
    return found


def list_drivers() -> list[CloudDriverSpec]:
    """Every shipped driver, by name (the folders are read in that order)."""
    return list(_registry().values())


def get(name: str) -> CloudDriverSpec:
    try:
        return _registry()[name or ""]
    except KeyError:
        raise UnknownCloudDriver(name) from None


def known(name: str) -> bool:
    return bool(name) and name in _registry()


def _login_command(spec: CloudDriverSpec) -> str:
    from flow_sdk.secrets.managers import current_os  # noqa: PLC0415  (lazy: managers load assets)

    return getattr(spec.login, current_os())


def _missing_tool(spec: CloudDriverSpec) -> str:
    """The program the driver runs when it is not on this machine, else "". Runs nothing."""
    from flow_sdk.secrets.managers import command_argv  # noqa: PLC0415

    argv = command_argv(spec.status or _login_command(spec), {})
    return argv[0] if argv and shutil.which(argv[0]) is None else ""


async def _account(spec: CloudDriverSpec) -> str:
    """The first line the driver's ``account`` prints; "" when it has none or it fails."""
    from flow_sdk.secrets.managers import command_argv  # noqa: PLC0415

    if not spec.account:
        return ""
    proc = await asyncio.create_subprocess_exec(
        *command_argv(spec.account, {}), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    lines = out.decode(errors="replace").strip().splitlines()
    return lines[0].strip() if proc.returncode == 0 and lines else ""


def _signed_out(spec: CloudDriverSpec, detail: str = "") -> CloudAccessSpec:
    return CloudAccessSpec(state=CloudAccess.SIGNED_OUT, can_login=bool(_login_command(spec)), detail=detail)


def last_access(name: str) -> Optional[CloudAccessSpec]:
    """The last answer for ``name``; None when it was never asked here, or is no driver. Runs nothing."""
    if name not in _last and not _logins.running(name):
        return None
    return _shown(name, _last.get(name) or CloudAccessSpec(state=CloudAccess.SIGNED_OUT))


def why_not_signed_in(name: str) -> str:
    """Why ``name``'s last login did not work; "" when it did, or since somebody signed in."""
    return _failed.get(name, "")


def _shown(name: str, access: CloudAccessSpec) -> CloudAccessSpec:
    """``access`` with the login that runs, or why the last one did not work."""
    why = why_not_signed_in(name) if access.state == CloudAccess.SIGNED_OUT else ""
    return access.model_copy(
        update={"waiting": _logins.running(name), "failed": bool(why), "detail": access.detail or why}
    )


def _tell(name: str) -> None:
    from flow_sdk.secrets import access as vaults  # noqa: PLC0415 — it calls back here
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    emit_tag(CHANGED_TAG, target_of("cloud_driver", name), {})
    vaults.cloud_changed(name)


def _keep(name: str, access: CloudAccessSpec) -> CloudAccessSpec:
    """``access``, told to the app when it is news. ``detail`` is not: it is for whoever asked."""
    before = last_access(name), why_not_signed_in(name)
    _last[name] = access.model_copy(update={"detail": ""})
    if access.state == CloudAccess.SIGNED_IN:
        _failed.pop(name, None)
    if (last_access(name), why_not_signed_in(name)) != before:
        _tell(name)
    return _shown(name, access)


def _links() -> dict:
    from flow_sdk.preferences import read_instance_pref  # noqa: PLC0415

    kept = read_instance_pref(PREF_BROWSER, {})
    return dict(kept) if isinstance(kept, dict) else {}


def linked_browser(name: str) -> str:
    """The browser ``name``'s login opens in, by id; "" when none is linked."""
    return str(_links().get(get(name).name) or "")


def link_browser(name: str, browser: str) -> None:
    """Link ``name``'s login to one of this machine's set-up browsers; "" unlinks. ``ValueError``
    for a browser that cannot be chosen, or a driver whose login cannot be pointed at one."""
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
    from flow_sdk.preferences import write_instance_pref  # noqa: PLC0415

    spec = get(name)
    browser = browser_choice.known_browser(browser)
    if browser and not spec.browser_env:
        raise ValueError(f"{spec.title or spec.name} opens its login wherever it decides; it cannot be linked to a browser")
    links = _links()
    if browser:
        links[spec.name] = browser
    elif links.pop(spec.name, None) is None:
        return
    write_instance_pref(PREF_BROWSER, links)


def _with_link(spec: CloudDriverSpec, access: CloudAccessSpec) -> CloudAccessSpec:
    """``access`` with the browser its login opens in and the ones that can be chosen."""
    if not spec.browser_env:
        return access
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
    from flow_sdk.core.browser_profiles import default_browser_name  # noqa: PLC0415

    choices = [CloudBrowserSpec(id=one.id, name=one.name) for one in browser_choice.machine_view() if one.pickable and not one.hidden]
    return access.model_copy(
        update={"browser": linked_browser(spec.name), "browsers": choices, "default_browser": default_browser_name()}
    )


def _login_env(spec: CloudDriverSpec) -> dict[str, str]:
    """What a login is run with so its page opens in the linked browser; nothing when none is linked."""
    from flow_sdk.core import browser_drivers  # noqa: PLC0415

    browser = linked_browser(spec.name) if spec.browser_env else ""
    return browser_drivers.opener_env(browser, spec.browser_env) if browser else {}


async def access_of(name: str, *, detail: str = "") -> CloudAccessSpec:
    """Is ``name``'s command line signed in on this machine, and as whom? Runs nothing that prompts."""
    return _keep(name, await _ask(get(name), detail))


async def _ask(spec: CloudDriverSpec, detail: str = "") -> CloudAccessSpec:
    from flow_sdk.secrets.managers import _run  # noqa: PLC0415 — the one runner that never reads stdout

    if _missing_tool(spec):
        return CloudAccessSpec(state=CloudAccess.NOT_INSTALLED, detail=detail)
    (code, _), who = await asyncio.gather(_run(spec.status, {}), _account(spec))
    access = (CloudAccessSpec(state=CloudAccess.SIGNED_IN, account=who, can_logout=bool(spec.logout), detail=detail)
              if code == 0 else _signed_out(spec, detail))
    return await asyncio.to_thread(_with_link, spec, access)  # it reads this machine's browsers from disk


async def change_access(name: str, change: AccessChange) -> CloudAccessSpec:
    """Sign ``name``'s command line in (it may ask the person in a browser) or out, or stop a login that runs, and
    answer the state after — with the tool's last line when it did not work. One login runs at a time: asking again
    joins it, and it goes on when whoever asked is gone."""
    from flow_sdk.secrets.access import ask_cloud_again  # noqa: PLC0415

    spec = get(name)
    if change != AccessChange.CANCEL and not (_login_command(spec) if change == AccessChange.LOGIN else spec.logout):
        return await access_of(name, detail=f"{spec.title or spec.name} has no {change.value} on this machine")
    if change == AccessChange.LOGIN:
        started = not _logins.running(name)
        login = _logins.begin(name, lambda: _login(spec), done=lambda access: _logged_in(name, access))
        if started:
            _failed.pop(name, None)
            _tell(name)
        access = await _logins.join(login)
        return _shown(name, access) if access else last_access(name) or await access_of(name)
    await _logins.cancel(name)
    if change == AccessChange.CANCEL:
        access, _ = await asyncio.gather(access_of(name), ask_cloud_again(name))
        return access
    code, err = await _logout(spec)
    access = await asyncio.to_thread(_with_link, spec, _signed_out(spec)) if code == 0 else await _ask(spec, err or "logout failed")
    await ask_cloud_again(name)
    return _keep(name, access)  # a logout that worked IS the state


async def _login(spec: CloudDriverSpec) -> CloudAccessSpec:
    from flow_sdk.secrets.access import ask_cloud_again  # noqa: PLC0415
    from flow_sdk.secrets.managers import _run  # noqa: PLC0415

    code, err = await _run(_login_command(spec), {}, _login_env(spec))
    if code != 0:
        _failed[spec.name] = err or "login failed"
    access, _ = await asyncio.gather(_ask(spec, why_not_signed_in(spec.name)), ask_cloud_again(spec.name))
    return access


async def _logout(spec: CloudDriverSpec) -> tuple[int, str]:
    """The driver's ``logout``, and the ``close`` of each secret manager read with it: a computer may still hold a
    sign-in of the manager's own. One that fails does not keep the other from running."""
    from flow_sdk.secrets.managers import _run, list_managers  # noqa: PLC0415

    ended = await _run(spec.logout, {})
    for close in [manager.close for manager in list_managers() if manager.cloud_provider == spec.name and manager.close]:
        await _run(close, {})
    return ended


def _logged_in(name: str, access: Optional[CloudAccessSpec]) -> None:
    """The login that ran ended with ``access``, or was stopped (None). News either way: nobody is asked any more."""
    if access is not None:
        _last[name] = access.model_copy(update={"detail": ""})
    _tell(name)


__all__ = [
    "AccessChange", "CHANGED_TAG", "CloudDriverSpec", "UnknownCloudDriver", "access_of", "change_access", "get", "known", "last_access",
    "link_browser", "linked_browser", "list_drivers", "why_not_signed_in",
]
