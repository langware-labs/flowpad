"""Secret managers — a driver over a tool that holds vaults (``agentic-assets/secret_manager/<name>/``).

A manager is self-contained in its asset folder, the way a data driver is: ``secret_manager.json``
(the :class:`SecretManagerSpec` — title, config fields, and the CLI commands per OS) and ``store.py``
(the one ``SecretStore`` subclass, registered under the manager's name). Nothing here knows a
manager by name; it reads the folder and asks.

    spec = get_manager(vault.manager)
    store = store_for(vault)                      # a SecretStore over that one vault
    ready = await run_check(vault)                # the manager's ``check`` exits 0
    await store.access()                          # open / sealed here (``ManagedStore``); ``secrets.access`` keeps it
    await run_grant(vault, "bob@acme.com")        # the manager's ``grant``
    cli_command(vault.manager, "login", "darwin")

Command templates name ``{vault}``, ``{email}`` and the vault's config keys. A command is split into
arguments BEFORE substitution and run without a shell, so a substituted value is one argument and
never shell syntax.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar, Mapping, Optional, Union

from flow_sdk.assets.python_module import load_package_module
from flow_sdk.schema.data_spec.secret_manager_spec import ManagerDiscoverySpec, OsCommandsSpec, SecretManagerSpec
from flow_sdk.schema.data_spec.secret_vault_spec import OpenFailure, VaultAccess, VaultAccessSpec
from flow_sdk.secrets.errors import SecretStoreError
from flow_sdk.secrets.store import SecretStore
from flow_sdk.utils.templates import Keep

logger = logging.getLogger(__name__)

SHIPPED_ROOT = Path(__file__).resolve().parents[1] / "system_projects" / "flowpad_assistant" / "agentic-assets" / "secret_manager"
MANIFEST_FILE = SecretManagerSpec.main_file
STORE_FILE = "store.py"
PACKAGE_PREFIX = "flowpad_secret_manager_"
OPS = ("install", "login", "check", "grant", "status", "close", "sign_in")
OSES = ("darwin", "linux", "win32")


class UnknownSecretManager(SecretStoreError, KeyError):
    code = "unknown_secret_manager"

    def __init__(self, name: str, known: list[str]) -> None:
        self.name = name
        SecretStoreError.__init__(self, f"no secret manager {name!r}; known: {', '.join(known) or 'none'}")

    def __str__(self) -> str:  # KeyError would repr the message
        return SecretStoreError.__str__(self)


class SecretManagerLoadError(SecretStoreError):
    code = "secret_manager_load"


# ── loading ────────────────────────────────────────────────────────────────


def read_manifest(folder: Path) -> SecretManagerSpec:
    try:
        spec = SecretManagerSpec.model_validate(json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise SecretManagerLoadError(f"{folder / MANIFEST_FILE} is unreadable or invalid: {exc}") from exc
    if spec.name != folder.name:
        raise SecretManagerLoadError(f"{folder / MANIFEST_FILE} names {spec.name!r}; the folder is {folder.name!r}")
    return spec


def _load_store(folder: Path, name: str) -> type[SecretStore]:
    """Import the folder's ``store.py`` in its own content-addressed package; its class must register as ``name``."""
    from flow_sdk.secrets.store import _TYPES  # noqa: PLC0415
    from flow_sdk.utils.hashing import folder_code_hash as content_hash  # noqa: PLC0415 — same hashing as data drivers

    if not (folder / STORE_FILE).is_file():
        raise SecretManagerLoadError(f"{folder} has no {STORE_FILE}")
    package = f"{PACKAGE_PREFIX}{name}_{content_hash(folder)[:8]}"
    try:
        module = load_package_module(folder, STORE_FILE[:-3], package)
    except Exception as exc:  # noqa: BLE001 — an asset's import error is a load error
        raise SecretManagerLoadError(f"{folder / STORE_FILE} failed to import: {type(exc).__name__}: {exc}") from exc
    cls = _TYPES.get(name)
    if cls is None or cls.__module__ != module.__name__:
        raise SecretManagerLoadError(f"{folder / STORE_FILE} must register a SecretStore with type_name {name!r}")
    return cls


@lru_cache(maxsize=1)
def _registry() -> dict[str, tuple[SecretManagerSpec, type[SecretStore]]]:
    found: dict[str, tuple[SecretManagerSpec, type[SecretStore]]] = {}
    if not SHIPPED_ROOT.is_dir():
        return found
    for folder in sorted(p for p in SHIPPED_ROOT.iterdir() if (p / MANIFEST_FILE).is_file()):
        try:
            spec = read_manifest(folder)
            found[spec.name] = (spec, _load_store(folder, spec.name))
        except SecretManagerLoadError as exc:
            logger.warning("[secrets] secret manager %s did not load: %s", folder.name, exc)
    return found


def load_managers() -> None:
    """Load every shipped manager (registers each store under its name). Idempotent."""
    _registry()


def list_managers() -> list[SecretManagerSpec]:
    return [spec for spec, _ in _registry().values()]


def get_manager(name: str) -> SecretManagerSpec:
    try:
        return _registry()[name][0]
    except KeyError:
        raise UnknownSecretManager(name, sorted(_registry())) from None


def store_class(name: str) -> type[SecretStore]:
    get_manager(name)
    return _registry()[name][1]


def store_for(vault: Any) -> SecretStore:
    """The ``SecretStore`` over one vault (a ``SecretVaultSpec`` or ``{manager, config}``)."""
    manager, config = vault_parts(vault)
    store_class(manager)
    return SecretStore.from_ref({"type": manager, "config": config})


# ── commands ───────────────────────────────────────────────────────────────


def current_os() -> str:
    return "win32" if sys.platform.startswith("win") else ("darwin" if sys.platform == "darwin" else "linux")


def cli_command(manager: Union[str, SecretManagerSpec], op: str, os: Optional[str] = None, **values: Any) -> str:
    """The manager's ``op`` command for ``os`` (default: this one); placeholders named in ``values`` filled in."""
    spec = manager if isinstance(manager, SecretManagerSpec) else get_manager(manager)
    if op not in OPS:
        raise ValueError(f"unknown op {op!r}; one of {', '.join(OPS)}")
    os = os or current_os()
    if os not in OSES:
        raise ValueError(f"unknown os {os!r}; one of {', '.join(OSES)}")
    raw = getattr(spec, op)
    template = getattr(raw, os) if isinstance(raw, OsCommandsSpec) else raw
    return template.format_map(_Keep({k: str(v) for k, v in values.items()})) if values else template


def command_argv(template: str, values: Mapping[str, Any]) -> list[str]:
    """``template`` as argv: split first, then fill each argument — a value never becomes syntax."""
    filled = _Keep({k: str(v) for k, v in values.items()})
    return [arg.format_map(filled) for arg in shlex.split(template)]


def _prepared(vault: Any, name: str = "") -> tuple["SecretManagerSpec", dict[str, Any]]:
    """The vault's manager and the values its commands are filled from: the config with the store's
    defaults filled in, plus ``vault`` (its name in the manager; ``name``, the project's, when unset)."""
    manager, config = vault_parts(vault)
    spec = get_manager(manager)
    config = _with_defaults(manager, config)
    return spec, {**config, "vault": _vault_name(vault, config) or name}


def vault_command(vault: Any, op: str, os: Optional[str] = None, *, name: str = "") -> tuple[list[str], dict[str, str]]:
    """The manager's ``op`` for this vault on ``os`` as ``(argv, env)`` — exactly what :func:`_run` runs.
    ``([], {})`` when the manager has no such command there."""
    spec, values = _prepared(vault, name)
    template = cli_command(spec, op, os)
    return (command_argv(template, values), command_env(spec.env, values)) if template else ([], {})


def shell_line(argv: list[str], env: Mapping[str, str], os: Optional[str] = None) -> str:
    """``argv`` with ``env`` as one shell line for ``os``: each argument quoted, so a value is never syntax."""
    if not argv:
        return ""
    if (os or current_os()) == "win32":
        line = subprocess.list2cmdline(argv)
        return "".join(f"set {k}={v}&& " for k, v in env.items()) + line
    return " ".join([*(f"{k}={shlex.quote(v)}" for k, v in env.items()), shlex.join(argv)])


def instructions_for(vault: Any, *, name: str = "") -> str:
    """The manager's own instructions for an agent using this vault (its folder's ``instructions.md``, the
    vault's config filled in like a command, ``{name}`` the vault's name in the project); "" when it ships none."""
    spec, values = _prepared(vault, name)
    try:
        text = (SHIPPED_ROOT / spec.name / "instructions.md").read_text(encoding="utf-8")
    except OSError:
        return ""
    return text.strip().format_map(_Keep({**{k: str(v) for k, v in values.items()}, "name": name}))


def tool_missing(vault: Any) -> str:
    """The tool the vault's manager drives (its ``check``'s program) when it is not on this machine, else "".
    Runs nothing — no unlock prompt — so it is cheap enough for every status read."""
    argv, _ = vault_command(vault, "check")
    return argv[0] if argv and shutil.which(argv[0]) is None else ""


async def run_check(vault: Any) -> bool:
    """True when the manager's ``check`` exits 0 for this vault on this machine."""
    spec, values = _prepared(vault)
    code, _ = await _run(spec.check, values, spec.env)
    return code == 0


class ManagedStore(SecretStore):
    """A store a secret manager holds: its access is the manager's own ``status`` / ``login`` / ``close``
    commands. A manager's ``store.py`` extends it, and overrides these when a command is not enough."""

    #: The manager's name, when the store is registered under another.
    manager: ClassVar[str] = ""

    @property
    def _vault(self) -> dict[str, Any]:
        return {"manager": self.manager or self.type_name, "config": self.config.model_dump(mode="json")}

    async def access(self) -> VaultAccessSpec:
        if self.connection:  # a bound account signs in elsewhere: the manager's commands do not answer for it
            return VaultAccessSpec(state=VaultAccess.UNKNOWN)
        return await self._ask()

    async def open(self) -> VaultAccessSpec:
        return await self._change(VaultAccess.OPEN)

    async def close(self) -> VaultAccessSpec:
        return await self._change(VaultAccess.SEALED)

    def why_not_opened(self, err: str) -> OpenFailure:
        """What ``err``, the ``login``'s last line, says went wrong — a manager that can tell overrides it."""
        return OpenFailure.OTHER

    async def _ask(self, detail: str = "") -> VaultAccessSpec:
        """The manager's ``status`` as a state — nothing that prompts; ``detail`` rides along."""
        if tool_missing(self._vault):
            return self._state(VaultAccess.NOT_INSTALLED, detail)
        spec, values = _prepared(self._vault)
        if not spec.status:
            return self._state(VaultAccess.UNKNOWN, detail)
        code, _ = await _run(spec.status, values, spec.env)
        return self._state(VaultAccess.OPEN if code == 0 else VaultAccess.SEALED, detail)

    async def _change(self, goal: VaultAccess) -> VaultAccessSpec:
        """Run ``login`` or ``close``. One that worked IS the state; one that did not asks the manager where it stands."""
        if self.connection:  # as :meth:`access`: the manager's sign-in is not the account this store acts as
            return await self.access()
        spec, values = _prepared(self._vault)
        opening = goal == VaultAccess.OPEN
        template = cli_command(spec, "login" if opening else "close")
        if not template:
            return await self._ask(f"{spec.title or spec.name} has no {'open' if opening else 'close'} on this machine")
        code, err = await _run(template, values, spec.env)
        if code == 0:
            return self._state(goal)
        after = await self._ask((spec.login_help if opening else "") or err or "failed")
        failure = self.why_not_opened(err) if opening else OpenFailure.NONE
        if after.state == VaultAccess.OPEN and failure != OpenFailure.DENIED:  # it is open all the same
            return after
        return after.model_copy(update={"failure": failure})

    def _state(self, state: VaultAccess, detail: str = "") -> VaultAccessSpec:
        """``state`` with what can be done from it: open what is not open, close what is."""
        spec = get_manager(self._vault["manager"])
        return VaultAccessSpec(
            state=state,
            detail=detail,
            can_open=state in (VaultAccess.SEALED, VaultAccess.UNKNOWN) and bool(cli_command(spec, "login")),
            can_close=state == VaultAccess.OPEN and bool(spec.close),
        )


# ── setting a vault up by itself (the add-vault screen) ─────────────────────


async def discover(manager: str, *, project_name: str, cloud: Any = None) -> Optional[ManagerDiscoverySpec]:
    """Ask ``manager``'s store what this machine has and which vault it proposes (``SecretStore.discover``).
    A stop for a sign-in carries the manager's own ``login_help`` when the store gave no detail. None: the
    manager cannot find out by itself."""
    spec = get_manager(manager)
    found = await store_class(manager).discover(project_name=project_name, cloud=cloud)
    if found is not None and found.needs == "sign_in" and not found.detail and spec.login_help:
        found = found.model_copy(update={"detail": spec.login_help})
    return found


async def sign_in(manager: str) -> tuple[bool, str]:
    """Run the manager's ``sign_in`` here (it may ask in its own app or browser): ``(worked, why not)``."""
    spec = get_manager(manager)
    template = cli_command(spec, "sign_in")
    if not template:
        return False, f"{spec.title or spec.name} has no sign-in on this machine"
    code, err = await _run(template, {}, {})
    return code == 0, ("" if code == 0 else (spec.login_help or err or "sign-in failed"))


async def prepare(vault: Any) -> None:
    """Make the place a vault names exist before it is saved (``SecretStore.prepare``)."""
    manager, config = vault_parts(vault)
    entry = _registry().get(manager)
    if entry is not None:  # a manager with no store here has nothing to make; saving it is refused elsewhere
        await entry[1].prepare(_with_defaults(manager, config))


def cloud_manager(provider: str) -> Optional[SecretManagerSpec]:
    """The manager that lists ``provider``'s cloud projects, or None."""
    return next((m for m in list_managers() if provider and m.cloud_provider == provider), None)


async def run_grant(vault: Any, email: str) -> None:
    """Give ``email`` read access to the vault; raises ``SecretStoreError`` with the tool's last line."""
    spec, values = _prepared(vault)
    code, err = await _run(spec.grant, {**values, "email": email}, spec.env)
    if code != 0:
        raise SecretStoreError(f"{spec.name} grant failed: {err or 'no detail'}")


def command_env(env: Mapping[str, str], values: Mapping[str, Any]) -> dict[str, str]:
    """The manager's ``env`` filled from ``values``; a variable left empty or unfilled is dropped."""
    filled = {k: v.format_map(_Keep({n: str(x) for n, x in values.items()})) for k, v in env.items()}
    return {k: v for k, v in filled.items() if v and "{" not in v}


async def _run(template: str, values: Mapping[str, Any], env: Optional[Mapping[str, str]] = None) -> tuple[int, str]:
    """``(exit code, last stderr line)``; 127 when the tool is not installed. Stdout is never read. Cancelled, it
    stops the command — that one process: it shares this server's process group."""
    if not template:
        return 1, "no command"
    argv = command_argv(template, values)
    if shutil.which(argv[0]) is None:
        return 127, f"{argv[0]} is not installed"
    # A file, not a pipe: a browser the command opens inherits it, and would keep a pipe open past the command's end.
    with tempfile.TemporaryFile() as err:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=err,
            env={**os.environ, **command_env(env or {}, values)},
        )
        try:
            await proc.wait()
        except asyncio.CancelledError:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise
        err.seek(0)
        lines = err.read().decode(errors="replace").strip().splitlines()
    return proc.returncode or 0, (lines[-1] if lines else "")


_Keep = Keep


def _with_defaults(manager: str, config: Mapping[str, Any]) -> dict[str, Any]:
    """The vault's config with the store's defaults filled in, so a command never sees an unfilled
    placeholder for a field the person left empty (a GCP vault with no prefix)."""
    try:
        spec = store_class(manager).config_spec
    except KeyError:  # a manager with no store of its own has no defaults
        return dict(config)
    return {**spec.model_validate(dict(config)).model_dump(), **{k: v for k, v in config.items() if k not in spec.model_fields}}


def vault_parts(vault: Any) -> tuple[str, dict[str, Any]]:
    """``(manager, config)`` of a ``SecretVaultSpec`` or ``{manager, config}``."""
    if isinstance(vault, Mapping):
        return str(vault["manager"]), dict(vault.get("config") or {})
    return str(vault.manager), dict(vault.config or {})


def _vault_name(vault: Any, config: Mapping[str, Any]) -> str:
    return str(config.get("vault") or (vault.get("name", "") if isinstance(vault, Mapping) else getattr(vault, "name", "")) or "")


__all__ = [
    "ManagedStore", "OSES", "SecretManagerSpec", "UnknownSecretManager", "cli_command", "cloud_manager", "discover",
    "get_manager", "instructions_for", "list_managers", "load_managers", "prepare",
    "run_check", "run_grant", "shell_line", "sign_in", "store_class", "store_for", "tool_missing",
    "vault_command", "vault_parts",
]
