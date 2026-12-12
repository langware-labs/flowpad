"""Cloud drivers — the command line of a cloud provider (``agentic-assets/cloud_driver/<name>/``).

Self-contained in its asset folder: ``cloud_driver.json`` (the :class:`CloudDriverSpec`). Shipped
folders only. Nothing here knows a provider by name; it reads the folder and runs its commands.

    spec = get("gcp")
    access = await access_of("gcp")              # signed_in / signed_out / not_installed, and who
    access = await change_access("gcp", AccessChange.LOGIN)

The sign-in is the MACHINE's: a logout signs out every terminal. Commands run the way a secret
manager's do (``secrets.managers``): split into arguments, no shell, output never read —
``status`` may print a token. Only ``account`` is read, and only its first line.
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from flow_sdk.schema.data_spec.cloud_driver_spec import CloudAccess, CloudAccessSpec, CloudDriverSpec

logger = logging.getLogger(__name__)

SHIPPED_ROOT = Path(__file__).resolve().parents[1] / "system_projects" / "flowpad_assistant" / "agentic-assets" / "cloud_driver"


class AccessChange(StrEnum):
    """What a person asks of a cloud command line's sign-in."""

    LOGIN = "login"
    LOGOUT = "logout"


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


async def access_of(name: str, *, detail: str = "") -> CloudAccessSpec:
    """Is ``name``'s command line signed in on this machine, and as whom? Runs nothing that prompts."""
    from flow_sdk.secrets.managers import _run  # noqa: PLC0415 — the one runner that never reads stdout

    spec = get(name)
    if _missing_tool(spec):
        return CloudAccessSpec(state=CloudAccess.NOT_INSTALLED, detail=detail)
    (code, _), who = await asyncio.gather(_run(spec.status, {}), _account(spec))
    if code == 0:
        return CloudAccessSpec(state=CloudAccess.SIGNED_IN, account=who, can_logout=bool(spec.logout), detail=detail)
    return _signed_out(spec, detail)


async def change_access(name: str, change: AccessChange) -> CloudAccessSpec:
    """Sign ``name``'s command line in (it may ask the person in a browser) or out, and answer the
    state after — with the tool's last line when it did not work."""
    from flow_sdk.secrets.managers import _run  # noqa: PLC0415

    spec = get(name)
    command = _login_command(spec) if change == AccessChange.LOGIN else spec.logout
    if not command:
        return await access_of(name, detail=f"{spec.title or spec.name} has no {change.value} on this machine")
    code, err = await _run(command, {})
    if code == 0 and change == AccessChange.LOGOUT:
        return _signed_out(spec)  # a logout that worked IS the state
    return await access_of(name, detail="" if code == 0 else (err or f"{change.value} failed"))


__all__ = ["AccessChange", "CloudDriverSpec", "UnknownCloudDriver", "access_of", "change_access", "get", "list_drivers"]
