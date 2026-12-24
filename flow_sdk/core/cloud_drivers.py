"""Cloud drivers — the command line of a cloud provider (``agentic-assets/cloud_driver/<name>/``).

Self-contained in its asset folder: ``cloud_driver.json`` (the :class:`CloudDriverSpec`). Shipped
folders only. Nothing here knows a provider by name; it reads the folder and runs its commands.

    spec = get("gcp")
    access = await access_of("gcp")              # signed_in / signed_out / not_installed, and who
    access = await change_access("gcp", AccessChange.LOGIN)

The sign-in is the MACHINE's: a logout signs out every terminal. An answer that differs from the last one
says :data:`CHANGED_TAG`, so every open window shows it, whichever one signed in. Commands run the way a secret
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


#: ``{driver: its last answer}``, in this process.
_last: dict[str, CloudAccessSpec] = {}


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


def _keep(name: str, access: CloudAccessSpec) -> CloudAccessSpec:
    """``access``, told to the app when it is news. ``detail`` is not: it is for whoever asked."""
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    news = access.model_copy(update={"detail": ""})
    if _last.get(name) != news:
        _last[name] = news
        emit_tag(CHANGED_TAG, target_of("cloud_driver", name), {})
    return access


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

    choices = [CloudBrowserSpec(id=one.id, name=one.name) for one in browser_choice.machine_view() if one.pickable and not one.hidden]
    return access.model_copy(update={"browser": linked_browser(spec.name), "browsers": choices})


def _login_env(spec: CloudDriverSpec) -> dict[str, str]:
    """What a login is run with so its page opens in the linked browser; nothing when none is linked."""
    from flow_sdk.core import browser_drivers  # noqa: PLC0415

    browser = linked_browser(spec.name) if spec.browser_env else ""
    return browser_drivers.opener_env(browser, spec.browser_env) if browser else {}


async def access_of(name: str, *, detail: str = "") -> CloudAccessSpec:
    """Is ``name``'s command line signed in on this machine, and as whom? Runs nothing that prompts."""
    from flow_sdk.secrets.managers import _run  # noqa: PLC0415 — the one runner that never reads stdout

    spec = get(name)
    if _missing_tool(spec):
        return _keep(spec.name, CloudAccessSpec(state=CloudAccess.NOT_INSTALLED, detail=detail))
    (code, _), who = await asyncio.gather(_run(spec.status, {}), _account(spec))
    access = (CloudAccessSpec(state=CloudAccess.SIGNED_IN, account=who, can_logout=bool(spec.logout), detail=detail)
              if code == 0 else _signed_out(spec, detail))
    return _keep(spec.name, await asyncio.to_thread(_with_link, spec, access))  # it reads this machine's browsers from disk


async def change_access(name: str, change: AccessChange) -> CloudAccessSpec:
    """Sign ``name``'s command line in (it may ask the person in a browser) or out, and answer the
    state after — with the tool's last line when it did not work."""
    from flow_sdk.secrets.managers import _run  # noqa: PLC0415

    spec = get(name)
    command = _login_command(spec) if change == AccessChange.LOGIN else spec.logout
    if not command:
        return await access_of(name, detail=f"{spec.title or spec.name} has no {change.value} on this machine")
    code, err = await _run(command, {}, _login_env(spec) if change == AccessChange.LOGIN else None)
    if code == 0 and change == AccessChange.LOGOUT:
        return _keep(spec.name, await asyncio.to_thread(_with_link, spec, _signed_out(spec)))  # a logout that worked IS the state
    return await access_of(name, detail="" if code == 0 else (err or f"{change.value} failed"))


__all__ = [
    "AccessChange", "CHANGED_TAG", "CloudDriverSpec", "UnknownCloudDriver", "access_of", "change_access", "get", "link_browser",
    "linked_browser", "list_drivers",
]
