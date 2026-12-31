from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from abc import ABC, abstractmethod
from typing import Any

from flow_sdk.core.capabilities.models import (
    CapabilityCheck,
    CapabilityKind,
    CapabilityResult,
    CapabilitySpec,
    CapabilityState,
    CapabilityValue,
    capability_kind_matches,
)
from flow_sdk.flowpad_types.vendors import VENDORS, vendor_by
from flow_sdk.schema.data_spec import DataSpec
from flow_sdk.schema.data_spec.returned_value_spec import PromptResult
from flow_sdk.utils.kind_registry import KindRegistry

logger = logging.getLogger(__name__)


class CapabilityRunner(ABC):
    spec: CapabilitySpec

    async def discover(self, probe: dict) -> CapabilityValue:
        """Produce this capability's typed value from a discovery sweep.

        ``probe`` is the shared env-probe result for the sweep (see
        ``discovery.run_discovery``). Default: no typed value — status-only
        capabilities report value None with the spec's value_type.
        """
        return CapabilityValue(
            kind=self.spec.kind,
            value=None,
            spec=self.spec.value_spec,
            message="No discoverable value for this capability.",
        )

    @abstractmethod
    async def test(self, scope=None) -> CapabilityResult: ...

    async def setup(self, scope=None) -> CapabilityResult:
        """Default install: start the capability's install agentic process.

        The browser needs the process id while the worker is still running, so
        install starts the prompt and returns immediately. A background monitor
        refreshes the capability row after the worker reaches a terminal state.
        """
        return await run_capability_install_process(self.spec)


class CliCapabilityRunner(CapabilityRunner):
    def __init__(
        self,
        *,
        spec: CapabilitySpec,
        executable: str,
        test_args: list[str] | None = None,
        timeout_seconds: float = 5.0,
        worker_type: str | None = None,
    ) -> None:
        self.spec = spec
        self.executable = executable
        self.test_args = test_args or ["--version"]
        self.timeout_seconds = timeout_seconds
        # Set for harness CLIs: the worker whose driver provides auth_probe.
        # Passed explicitly at registration (like MCPCapabilityRunner's
        # worker_type) rather than parsed back out of the kind string.
        self.worker_type = worker_type

    def locate_on_process_path(self) -> str | None:
        """The executable as THIS process can find it, with no sweep — what the spawn path's
        lazy resolution asks (``discovery.resolve_capability_value``)."""
        return shutil.which(self.executable)

    def value_from_executable_path(self, resolved: str | None, *, source: str = "the terminal PATH") -> CapabilityValue:
        """This capability's typed value for an already-resolved executable path.

        Split out of :meth:`discover` and deliberately SYNC: the work is a
        dirname and an ``FSRef``, and the spawn path needs to build the same
        value without a sweep and without an event loop (see
        ``discovery.resolve_capability_value``). One construction, so a lazily
        resolved value and a swept one are the same shape by definition.

        ``source`` only names where the path came from, for the message.
        """
        import os

        from flow_sdk.fs_store.fs_ref import FSRef

        if not resolved:
            return CapabilityValue(
                kind=self.spec.kind,
                value=None,
                spec=self.spec.value_spec,
                message=f"{self.executable} CLI was not found on {source}.",
            )
        folder = os.path.dirname(resolved)
        return CapabilityValue(
            kind=self.spec.kind,
            value=FSRef(folder).to_dict(),
            spec=self.spec.value_spec,
            message=f"{self.executable} CLI found in {folder}.",
        )

    async def discover(self, probe: dict) -> CapabilityValue:
        """Value = the CLI's bin FOLDER (FSRef dict), resolved by the sweep's
        env probe against the terminal PATH (PATH order = tie-break). The
        folder — not the binary — is the value: prepended to a spawn PATH it
        resolves both argv[0] and the ``#!/usr/bin/env node`` shebang."""
        return self.value_from_executable_path((probe.get("executables") or {}).get(self.executable))

    def _discovered_folder(self) -> str | None:
        """The discovered bin folder from the capability value (None = absent)."""
        from flow_sdk.core.capabilities.discovery import get_capability_value

        value = get_capability_value(self.spec.kind)
        if value is None or not isinstance(value.value, dict):
            return None
        return value.value.get("path") or None

    def _resolve(self) -> str | None:
        """Executable path from the discovered value — trusts the discovery
        sweep (re-verification happens on refresh/test, not on display)."""
        import os

        folder = self._discovered_folder()
        return os.path.join(folder, self.executable) if folder else None

    def _not_found_result(self) -> CapabilityResult:
        return CapabilityResult(
            ok=False,
            available=False,
            message=f"{self.executable} CLI was not found in PATH.",
            details={"executable": self.executable},
        )

    async def test(self, scope=None) -> CapabilityResult:
        # Disk-verified resolution (PATHEXT-aware on Windows) — test actually
        # executes the binary, so a stale discovered folder must surface here.
        folder = self._discovered_folder()
        path = shutil.which(self.executable, path=folder) if folder else None
        if not path:
            return self._not_found_result()
        try:
            # The version run and the auth probe are independent subprocesses —
            # run them concurrently (_auth_details never raises).
            proc, auth = await asyncio.gather(
                asyncio.to_thread(
                    subprocess.run,
                    [path, *self.test_args],
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                ),
                self._auth_details(),
            )
        except subprocess.TimeoutExpired:
            return CapabilityResult(
                ok=False,
                available=True,
                message=f"{self.executable} CLI test timed out.",
                details={"executable": self.executable, "path": path, "timeout_seconds": self.timeout_seconds},
            )
        except Exception as exc:
            return CapabilityResult(
                ok=False,
                available=True,
                message=f"{self.executable} CLI test failed: {exc}",
                details={"executable": self.executable, "path": path},
            )
        output = (proc.stdout or proc.stderr or "").strip()
        details = {
            "executable": self.executable,
            "path": path,
            "returncode": proc.returncode,
            "output": output[:1000],
        }
        if auth is not None:
            details["auth"] = auth
        return CapabilityResult(
            ok=proc.returncode == 0,
            available=True,
            message=f"{self.executable} CLI test {'passed' if proc.returncode == 0 else 'failed'}.",
            details=details,
        )

    async def _auth_details(self) -> dict | None:
        """Login state for harness CLIs, merged into the test result so the
        capabilities window shows it. Best-effort: auth can never fail the
        test action, and runners without a worker_type report nothing."""
        if self.worker_type is None:
            return None
        try:
            from flow_sdk.builtin.agentic_process.cli_drivers import get_driver

            return (await get_driver(self.worker_type).auth_probe()).to_json()
        except Exception as exc:
            logger.debug("auth probe for %s failed: %s", self.spec.kind, exc)
            return None


class PythonModuleCapabilityRunner(CliCapabilityRunner):
    """A harness that is a Python package run as ``python -m <module>``, not a binary on PATH.

    Installed ⇔ every distribution in ``requires`` is present in THIS interpreter's environment;
    the executable is this interpreter. The value keeps the CLI runner's shape — the bin FOLDER —
    so every reader of it (``worker_bin_folder``, the spawn PATH pin, ``test``) is unchanged.

    Presence is read from package metadata, never by importing: a harness like deepagents takes
    seconds to import, and this answers on the spawn path.
    """

    def __init__(self, *, spec: CapabilitySpec, module: str, requires: tuple[str, ...], worker_type: str | None = None) -> None:
        import sys
        from pathlib import Path

        super().__init__(
            spec=spec,
            executable=Path(sys.executable).name,
            test_args=["-m", module, "--version"],
            worker_type=worker_type,
        )
        self.module = module
        self.requires = tuple(requires)

    def missing_distributions(self) -> list[str]:
        from importlib import metadata

        missing = []
        for name in self.requires:
            try:
                metadata.version(name)
            except metadata.PackageNotFoundError:
                missing.append(name)
        return missing

    def locate_on_process_path(self) -> str | None:
        import sys

        return None if self.missing_distributions() else sys.executable

    def value_from_executable_path(self, resolved: str | None, *, source: str = "this Python environment") -> CapabilityValue:
        value = super().value_from_executable_path(resolved, source=source)
        if not resolved:
            missing = ", ".join(self.missing_distributions()) or ", ".join(self.requires)
            value.message = f"{self.spec.name} is not installed in {source} (missing: {missing})."
        return value

    async def discover(self, probe: dict) -> CapabilityValue:
        """The terminal-PATH probe has nothing to say about a package: ask the environment."""
        return self.value_from_executable_path(self.locate_on_process_path())


class CapabilityReferenceRunner(CapabilityRunner):
    """A capability that is a pointer to another capability.

    The live target is the entity row's ``reference_kind`` (falling back to
    the spec's seed default). check/install/test resolve the referenced kind
    in turn via the registry, and stamp ``details.reference_kind`` so callers
    learn which concrete capability the reference resolved to. References may
    not chain (a reference pointing at another reference fails fast).
    """

    def __init__(self, *, spec: CapabilitySpec, allowed_query: str) -> None:
        self.spec = spec
        # Ontological constraint for valid targets, e.g. "harness" → harness.*
        self.allowed_query = allowed_query

    async def resolve_reference_kind(self) -> str | None:
        from flow_sdk.builtin.capability import Capability

        capability = await Capability.get_by_kind(self.spec.kind)
        reference = (capability.reference_kind if capability else None) or self.spec.reference_kind
        return reference.strip().lower() if reference else None

    # Back-compat alias (pre-discovery callers used the private name).
    _resolve_reference_kind = resolve_reference_kind

    async def discover(self, probe: dict) -> CapabilityValue:
        """Mirror the referenced capability's freshly-discovered value.

        ``run_discovery`` discovers concrete targets before references, so
        the dict read here is current within the sweep.
        """
        from flow_sdk.core.capabilities.discovery import get_capability_value

        reference = await self.resolve_reference_kind()
        failure = self._target_failure(reference)
        if failure is not None:
            return CapabilityValue(
                kind=self.spec.kind,
                value=None,
                spec=self.spec.value_spec,
                message=failure.message,
            )
        target = get_capability_value(reference)
        if target is None:
            return CapabilityValue(
                kind=self.spec.kind,
                value=None,
                spec=self.spec.value_spec,
                message=f"Referenced capability {reference!r} has no discovered value.",
            )
        return CapabilityValue(
            kind=self.spec.kind,
            value=target.value,
            spec=target.spec or self.spec.value_spec,
            message=f"Mirrors {reference}: {target.message}",
        )

    def _target_failure(self, reference: str | None) -> CapabilityResult | None:
        """Validate the reference target; return a failure result or None when valid."""
        if not reference:
            return CapabilityResult(
                ok=False,
                available=False,
                message=f"No capability referenced — set reference_kind to a {self.allowed_query}.* capability.",
                details={"allowed_query": self.allowed_query},
            )
        if reference == self.spec.kind or not capability_kind_matches(self.allowed_query, reference):
            return CapabilityResult(
                ok=False,
                available=False,
                message=f"Invalid reference {reference!r} — must be a {self.allowed_query}.* capability.",
                details={"reference_kind": reference, "allowed_query": self.allowed_query},
            )
        try:
            target_runner = get_capability_registry().get(reference)
        except KeyError:
            return CapabilityResult(
                ok=False,
                available=False,
                message=f"Referenced capability {reference!r} is not registered.",
                details={"reference_kind": reference},
            )
        if isinstance(target_runner, CapabilityReferenceRunner):
            return CapabilityResult(
                ok=False,
                available=False,
                message=f"Reference {reference!r} points at another reference — chains are not supported.",
                details={"reference_kind": reference},
            )
        return None

    async def _delegate(self, action: str, scope=None) -> CapabilityResult:
        reference = await self._resolve_reference_kind()
        failure = self._target_failure(reference)
        if failure is not None:
            return failure
        check: CapabilityCheck = await getattr(get_capability_registry(), action)(reference, scope=scope)
        result = check.result
        return result.model_copy(update={"details": {**result.details, "reference_kind": reference}})

    async def test(self, scope=None) -> CapabilityResult:
        return await self._delegate("test", scope)

    async def setup(self, scope=None) -> CapabilityResult:
        return await self._delegate("setup", scope)


class ChromeAuthenticatedBrowsingRunner(CapabilityRunner):
    def __init__(self, spec: CapabilitySpec) -> None:
        self.spec = spec

    async def test(self, scope=None) -> CapabilityResult:
        return await run_chrome_authenticated_probe()


class GhCliCapabilityRunner(CliCapabilityRunner):
    """GitHub CLI: available ⇔ installed AND authenticated.

    Unlike harness CLIs (whose auth lives in the worker driver), gh's auth is
    probed here: ``gh auth token`` is offline and fast, exiting non-zero when
    no credential is stored (an env ``GH_TOKEN`` counts as authenticated —
    that's a real, usable credential).
    """

    async def test(self, scope=None) -> CapabilityResult:
        path = self._resolve()
        if not path:
            result = self._not_found_result()
            result.details["installed"] = False
            return result
        authenticated = await self._is_authenticated(path)
        return CapabilityResult(
            ok=True,
            available=authenticated,
            message=(
                "gh CLI is installed and authenticated."
                if authenticated
                else "gh CLI is installed but not logged in — run the GitHub login."
            ),
            details={
                "executable": self.executable,
                "path": path,
                "installed": True,
                "authenticated": authenticated,
            },
        )

    async def _is_authenticated(self, path: str) -> bool:
        proc = await asyncio.to_thread(
            subprocess.run,
            [path, "auth", "token", "--hostname", "github.com"],
            capture_output=True,
            text=True,
            timeout=self.timeout_seconds,
        )
        return proc.returncode == 0 and bool((proc.stdout or "").strip())

    async def _auth_details(self) -> dict | None:
        # gh has no worker driver — probe login state directly (network-verified
        # ``gh auth status``, unlike check()'s offline token read).
        path = self._resolve()
        if not path:
            return None
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [path, "auth", "status", "--hostname", "github.com"],
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
        except Exception:
            return None
        output = (proc.stdout or proc.stderr or "").strip()
        return {
            "status": "logged_in" if proc.returncode == 0 else "logged_out",
            "verified": True,
            "output": output[:1000],
        }

    @property
    def device_login_spec(self):
        spec = gh_device_login_spec()
        # The backend process PATH may not see gh (discovery resolves against
        # the login-shell PATH) — pin the discovered absolute path into argv.
        path = self._resolve()
        if path:
            import dataclasses

            spec = dataclasses.replace(spec, login_argv=(path, *spec.login_argv[1:]))
        return spec

    async def login_probe(self):
        """WorkerAuthResult-shaped probe for the device-login machinery."""
        from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import (
            WorkerAuthResult,
            WorkerAuthStatus,
        )

        path = self._resolve()
        if not path:
            return WorkerAuthResult(
                status=WorkerAuthStatus.NOT_INSTALLED,
                message="gh CLI is not installed.",
            )
        authenticated = await self._is_authenticated(path)
        return WorkerAuthResult(
            status=WorkerAuthStatus.LOGGED_IN if authenticated else WorkerAuthStatus.LOGGED_OUT,
            verified=True,
            message="gh is authenticated." if authenticated else "gh is not logged in.",
        )


def gh_device_login_spec():
    """gh's RFC-8628 device flow (one-time code shown in the terminal, approved
    at github.com/login/device). Lazily imported: auth_probe sits under the
    heavy agentic_process package which core/capabilities must not load at
    import time."""
    import re

    from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import DeviceLoginSpec

    return DeviceLoginSpec(
        login_argv=("gh", "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"),
        url_re=re.compile(r"(https://github\.com/login/device)"),
        code_re=re.compile(r"one-time code:\s*([A-Z0-9]{4}-[A-Z0-9]{4})"),
        accepts_code_paste=False,
    )


class GithubAccountRunner(CapabilityRunner):
    """Parent GitHub capability: "a GitHub connection FlowPad can use".

    Available via EITHER the connected account's OAuth token (the clone-from-git
    flow's credential) OR an authenticated gh CLI. Deliberately NOT modeled as
    ``dependent_capability_kinds`` on gh — the dependency cascade would block
    the parent whenever gh is absent, but OAuth alone must suffice.
    """

    def __init__(self, spec: CapabilitySpec) -> None:
        self.spec = spec

    async def _oauth_token(self) -> str | None:
        # request user → local user → hub; background contexts (discovery
        # sweep, the OAuth poll task) have no request user. Never raises.
        from flow_sdk.core.oauth.provider_registry import GITHUB, token_for  # noqa: PLC0415

        return await token_for(GITHUB)

    async def test(self, scope=None) -> CapabilityResult:
        if scope is not None and getattr(scope, "scope_type", None) == "project":
            from flow_sdk.builtin.project import Project
            from flow_sdk.fs_store.origin.git_origin import GitOrigin
            from flow_sdk.utils.git import git_remote_access

            project = await Project.get_by_id(scope.scope_id)
            root = project.fs_storage_mount_path if project else None
            if not root:
                return CapabilityResult(
                    ok=False,
                    available=False,
                    message="Project has no local Git workspace.",
                    details={"reason": "no-workspace"},
                )
            origin = await asyncio.to_thread(GitOrigin.for_asset_path, root)
            if origin is None:
                return CapabilityResult(
                    ok=False,
                    available=False,
                    message="Project has no Git repository and remote.",
                    details={"reason": "no-git-remote"},
                )
            token = await self._oauth_token()
            accessible, branch = await git_remote_access(origin.clone_url(), token=token)
            return CapabilityResult(
                ok=True,
                available=accessible,
                message=(
                    "Project GitHub remote is accessible." if accessible else "Project GitHub remote is not accessible."
                ),
                details={
                    "scope_type": "project",
                    "scope_id": scope.scope_id,
                    "clone_url": origin.clone_url(),
                    "default_branch": branch,
                    "authenticated": bool(token),
                },
            )
        if await self._oauth_token():
            return CapabilityResult(
                ok=True,
                available=True,
                message="GitHub account is connected (OAuth).",
                details={"method": "oauth"},
            )
        gh_check = await get_capability_registry().test(CapabilityKind.GITHUB_GH.value)
        if gh_check.result.available:
            return CapabilityResult(
                ok=True,
                available=True,
                message="GitHub is reachable through the authenticated gh CLI.",
                details={"method": "gh"},
            )
        return CapabilityResult(
            ok=True,
            available=False,
            message="Connect GitHub (OAuth) or authenticate the gh CLI.",
            details={"method": None},
        )

    async def setup(self, scope=None) -> CapabilityResult:
        return CapabilityResult(
            ok=False,
            available=False,
            message="GitHub connects via OAuth or gh login — use the GitHub setup journey.",
            details={},
        )


GH_INSTALL_PROMPT = (
    "Install the GitHub CLI (`gh`) on this machine using the appropriate "
    "package manager (brew on macOS, apt/dnf on Linux, winget on Windows) and "
    "verify `gh --version` works. Do NOT run `gh auth login` — authentication "
    "is a separate interactive step the user completes themselves. Be concise "
    "and proceed autonomously."
)


# Generic setup prompt for a capability with no curated instructions of its
# own. Connector-specific prompts (e.g. "set up email access") come from the
# connector catalog (core/capabilities/connectors.py) via spec.install_prompt;
# this is the fallback when none is provided.
DEFAULT_INSTALL_PROMPT = (
    "Set up and verify this capability on the local machine. Inspect what is "
    "already installed/configured, perform any installation or configuration "
    "needed to make it available, and confirm it works. Be concise and do not "
    "ask for confirmation — proceed autonomously."
)
_INSTALL_MONITOR_TASKS: set[asyncio.Task] = set()


def install_prompt_for_spec(spec: CapabilitySpec) -> str:
    """The full prompt the install worker runs: WHAT to install, then how.

    The body alone says "this capability" with no antecedent — the worker was
    being asked to install something without being told what. The kind is the
    unambiguous handle (``harness.codex.cli``), the name is what the user sees,
    and the homepage is where the real install instructions live. Prepended to
    the connector-supplied ``spec.install_prompt`` too, so a custom prompt gets
    the same identity without every catalog entry having to restate it.
    """
    target = f"Capability to install: {spec.name} ({spec.kind})."
    if spec.homepage_url:
        target += f" Official page with install instructions: {spec.homepage_url}"
    return f"{target}\n\n{spec.install_prompt or DEFAULT_INSTALL_PROMPT}"


async def resolve_default_harness_kind() -> str:
    """Resolve the user-selected default harness capability to a concrete leaf."""
    check = await get_capability_registry().test(CapabilityKind.HARNESS.value)
    reference = check.result.details.get("reference_kind")
    if not check.result.available or not isinstance(reference, str):
        raise RuntimeError(f"Default harness is not available: {check.result.message}")
    return reference


async def resolve_default_worker_type() -> str:
    """Resolve the persisted default-harness reference to a process worker type.

    Unlike ``resolve_default_harness_kind`` this is a selection lookup, not an
    availability probe: process creation must honor the user's selected
    harness, while the worker launch path reports installation/auth failures.
    """
    registry = get_capability_registry()
    runner = registry.get(CapabilityKind.HARNESS.value)
    if not isinstance(runner, CapabilityReferenceRunner):
        raise RuntimeError("Default harness capability is not a reference")
    harness_kind = await runner.resolve_reference_kind()
    if not harness_kind:
        raise RuntimeError("Default harness does not reference a concrete capability")
    worker_type = registry.worker_type_for_kind(harness_kind)
    if not worker_type:
        raise RuntimeError(f"Default harness {harness_kind!r} has no process worker type")
    return worker_type


def bootstrap_worker_type() -> str | None:
    """The installed ``Vendor.bootstrap`` worker, or None.

    The worker of last resort for a BUILTIN process: a harness that ships inside FlowPad's own
    environment and needs only an LLM endpoint, so a box with no CLI installed can still run the
    process that installs one.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_is_installed

    return next((v.worker_type for v in VENDORS if v.bootstrap and worker_is_installed(v.key)), None)


async def resolve_builtin_worker_type() -> str:
    """The worker a BUILTIN process (a capability install, a wizard step) runs on.

    The user's selected harness whenever it is actually installed — it is their tool, and their
    login funds it. Only when it is not does the bootstrap worker step in. With neither, the
    selected worker is returned anyway so the launch path reports "not installed" by name.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_is_installed

    try:
        selected = await resolve_default_worker_type()
    except Exception:
        fallback = bootstrap_worker_type()
        if fallback is None:
            raise
        return fallback
    if worker_is_installed(selected):
        return selected
    return bootstrap_worker_type() or selected


def install_worker_type(harness_kind: str) -> str:
    """The AgenticProcess ``worker_type`` for a harness leaf kind.

    Only the worker is decided here. The rest of the install bundle
    (permissions, model, system prompt) belongs to the `capability-installer`
    Agent — this used to also build a whole vendor options object whose only
    content was ``permission_mode``, which the Agent now declares.
    """
    vendor = vendor_by("capability_kind", harness_kind)
    if vendor is None:
        raise RuntimeError(f"Unsupported install harness kind: {harness_kind}")
    return vendor.worker_type


def _schedule_install_monitor(process_id: str, kind: str) -> None:
    task = asyncio.create_task(
        _monitor_capability_install_process(process_id, kind),
        name=f"capability-install-{kind}:{process_id[:8]}",
    )
    _INSTALL_MONITOR_TASKS.add(task)
    task.add_done_callback(_INSTALL_MONITOR_TASKS.discard)


def _last_setup_parts(capability: Any) -> tuple[dict, dict]:
    """The persisted setup-start result and its details dict, tolerating absence."""
    started = capability.last_setup if isinstance(capability.last_setup, dict) else {}
    details = started.get("details") if isinstance(started.get("details"), dict) else {}
    return started, details


async def _monitor_capability_install_process(process_id: str, kind: str) -> None:
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.capability import Capability

    capability = await Capability.get_by_kind(kind)
    if capability is None:
        return
    try:
        process = await AgenticProcess.get_by_id(process_id)
        if process is None:
            raise RuntimeError(f"Install process {process_id} was not found.")
        await process.wait()
        # Re-discover before checking: a fresh install may live in a PATH dir
        # (or new version-manager dir) the previous sweep didn't know about. The
        # status layer's refresh, so the install reaches every status reader.
        from flow_sdk.core.status import refresh_status

        await refresh_status([kind])
        check = await get_capability_registry().test(kind)
        capability.last_check = check.result.model_dump(mode="json")
        started, started_details = _last_setup_parts(capability)
        capability.last_setup = CapabilityResult(
            ok=bool(started.get("ok", True)) and check.result.ok,
            available=check.result.available,
            message=f"{started.get('message') or 'Install process completed.'} {check.result.message}",
            # install_finalized distinguishes this terminal write from the
            # install-START write (same process_id) — setupCapability waits on it.
            details={**started_details, **check.result.details, "install_finalized": True},
            process_id=process_id,
            answer=started.get("answer"),
        ).model_dump(mode="json")
        capability.state = capability.derive_state(check.result, attempted=True)
        await capability.save(notify=True)
    except Exception as exc:
        started, started_details = _last_setup_parts(capability)
        capability.last_setup = CapabilityResult(
            ok=False,
            available=False,
            message=f"Install process failed: {exc}",
            details={**started_details, "error": str(exc), "install_finalized": True},
            process_id=process_id,
            answer=started.get("answer"),
            state=CapabilityState.ERROR.value,
        ).model_dump(mode="json")
        capability.state = CapabilityState.ERROR.value
        await capability.save(notify=True)


async def run_capability_install_process(spec: CapabilitySpec) -> CapabilityResult:
    """Start a capability's install as a headless agentic process.

    The worker runs ``install_prompt_for_spec(spec)`` — the target capability
    named up front, then the spec's ``install_prompt`` (or
    ``DEFAULT_INSTALL_PROMPT``) — using the default harness selected by the
    ``harness`` capability. The result carries ``process_id`` immediately so UI
    surfaces can show/open the run while it is still active.
    """

    from flow_sdk.builtin.agent_registry import get_agent_local_deployment
    from flow_sdk.builtin.capability import capability_id_for_kind
    from flow_sdk.builtin.deployment import AgentUnavailable
    from flow_sdk.instance_settings import get_instance_settings

    prompt = install_prompt_for_spec(spec)
    workdir = get_instance_settings().instance_dir / "capability-installs"
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        try:
            # An availability PROBE (unlike the wizard's selection lookup in
            # ``resolve_builtin_worker_type``): an install must run on a harness that works NOW.
            harness_kind = await resolve_default_harness_kind()
            worker_type = install_worker_type(harness_kind)
        except Exception:
            # No harness is available — the fresh-install case this process exists for. The
            # bootstrap worker needs no CLI, so it can run the install that provides one.
            worker_type = bootstrap_worker_type()
            if worker_type is None:
                raise
            harness_kind = vendor_by("worker_type", worker_type).capability_kind
    except Exception as exc:
        return _install_failed(
            "Install process could not start",
            PromptResult.not_yet(f"No harness can run the install: {exc}", ran=False),
            {"prompt": prompt},
        )

    target_typeid_str = f"capability-{capability_id_for_kind(spec.kind)}"
    # Identity (permissions, model, system prompt) comes from the named
    # `capability-installer` Agent; only the WORKER is decided here, because it
    # follows whichever harness the `harness` capability resolved — which the
    # agent cannot know in advance. create_process() keeps the two-step shape below:
    # save with notify, then prompt, so the caller can report either failure
    # separately and hand back process_id even when the start fails.
    deployment = await get_agent_local_deployment("capability-installer")
    details = {"prompt": prompt, "harness_kind": harness_kind, "worker_type": worker_type}
    try:
        process = await deployment.create_process(
            prompt,
            worker_type=worker_type,
            name=f"Install {spec.name}",
            workdir=str(workdir),
            context_data={
                "capability_kind": spec.kind,
                "install_prompt": prompt,
                "install_harness_kind": harness_kind,
            },
            target_typeid_str=target_typeid_str,
        )
    except AgentUnavailable as gone:
        return _install_failed("Install process could not start", gone.answer(), details)
    await process.save(notify=True)
    started = await process.send_turn(prompt)
    if not started.ok:
        return _install_failed("Install process failed to start", started, details, process.id)

    _schedule_install_monitor(process.id, spec.kind)
    return CapabilityResult(
        ok=True,
        available=False,
        message="Install process started.",
        details=details,
        process_id=process.id,
        answer=started,
    )


def _install_failed(
    what: str, answer: PromptResult, details: dict, process_id: str | None = None
) -> CapabilityResult:
    return CapabilityResult(
        ok=False,
        available=False,
        message=f"{what}: {answer.detail}",
        details=details,
        process_id=process_id,
        answer=answer,
    )


async def run_chrome_authenticated_probe() -> CapabilityResult:
    import secrets

    from flow_sdk.builtin.agent_registry import get_agent_local_deployment
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.capability import capability_id_for_kind
    from flow_sdk.builtin.deployment import AgentUnavailable
    from flow_sdk.instance_settings import get_instance_settings

    nonce = f"flowpad-capability-{secrets.token_hex(8)}"
    probe_dir = get_instance_settings().instance_dir / "capability-probes"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe_file = probe_dir / "chrome-authenticated-probe.html"
    probe_file.write_text(
        f'<!doctype html><html><body><main id="flowpad-capability-probe">{nonce}</main></body></html>',
        encoding="utf-8",
    )

    target_typeid_str = f"capability-{capability_id_for_kind(CapabilityKind.CHROME_AUTHENTICATED.value)}"
    prompt = (
        "Use Chrome browsing to open this URL and read the exact text inside "
        f"#flowpad-capability-probe: {probe_file.as_uri()}\n"
        f"Return only the exact text. Expected value: {nonce}"
    )
    # The `chrome-auth` Agent declares the whole bundle — including
    # `cli_options: {chrome: true}`, the Claude-specific flag this probe exists
    # to exercise. Built here but run through AgenticProcess.run below, which is
    # what returns the reply text the nonce check needs.
    deployment = await get_agent_local_deployment("chrome-auth")

    def _failed(answer: PromptResult, process_id: str | None = None) -> CapabilityResult:
        return CapabilityResult(
            ok=False,
            available=False,
            message=f"Authenticated Chrome browsing probe failed: {answer.detail}",
            details={"expected": nonce, "probe_url": probe_file.as_uri()},
            process_id=process_id,
            answer=answer,
        )

    try:
        process = await deployment.create_process(
            prompt,
            name="Chrome authenticated browsing capability probe",
            workdir=str(probe_dir),
            context_data={
                "capability_kind": CapabilityKind.CHROME_AUTHENTICATED.value,
                "probe_url": probe_file.as_uri(),
                "expected_value": nonce,
            },
            target_typeid_str=target_typeid_str,
        )
    except AgentUnavailable as gone:
        return _failed(gone.answer())
    await process.save(notify=True)

    result = await AgenticProcess.run(
        prompt,
        id=process.id,
        name=process.name,
        workdir=str(probe_dir),
        cli_config=process.cli_config,
        context_data=process.context_data,
        target_typeid_str=target_typeid_str,
        visible=False,
        # The probe drives the interactive transport on purpose; ``run`` is headless by default.
        pty_mode=True,
    )
    if not result.ok:
        return _failed(result, process.id)
    text = (result.text or "").strip()
    ok = nonce in text
    # The session lives on the process that ran it — the answer names it, never copies it.
    ran = await AgenticProcess.get_by_id(process.id)
    return CapabilityResult(
        ok=ok,
        available=ok,
        message="Authenticated Chrome browsing probe passed."
        if ok
        else "Authenticated Chrome browsing probe returned the wrong value.",
        details={
            "expected": nonce,
            "actual": text[:1000],
            "probe_url": probe_file.as_uri(),
            "session_id": getattr(ran, "session_id", "") or "",
        },
        process_id=process.id,
        answer=result,
    )


def get_default_capability_specs() -> list[CapabilitySpec]:
    # Harness CLI values are typed as FOLDER (RecordType.FOLDER): the value is
    # the discovered bin directory (FSRef dict) workers prepend to spawn PATH.
    _FOLDER = DataSpec.parse("fs_ref")  # the value is an FSRef dict
    return [
        CapabilitySpec(
            name="Default harness",
            kind=CapabilityKind.HARNESS.value,
            description="The harness used by default. References a concrete harness capability.",
            icon="Link",
            value_spec=_FOLDER,
            reference_kind=CapabilityKind.CLAUDE_CLI.value,
        ),
        CapabilitySpec(
            name="Claude CLI",
            kind=CapabilityKind.CLAUDE_CLI.value,
            latest_version_npm="@anthropic-ai/claude-code",
            description="Claude Code command-line harness.",
            icon="Bot",
            value_spec=_FOLDER,
            homepage_url="https://docs.anthropic.com/en/docs/claude-code/getting-started",
            # Anthropic's native installers: they fetch a signed binary into
            # ``~/.local/bin`` and need NOTHING preinstalled — no node, no npm,
            # no Homebrew. curl ships with macOS and with Windows 10 1803+.
            #
            # Each one re-exports the bin dir onto PATH before verifying,
            # because the installer edits the shell rc / the user's registry
            # PATH and neither reaches the shell that is already running.
            install_commands={
                "darwin": (
                    "curl -fsSL https://claude.ai/install.sh | bash"
                    ' && export PATH="$HOME/.local/bin:$PATH" && claude --version'
                ),
                "linux": (
                    "curl -fsSL https://claude.ai/install.sh | bash"
                    ' && export PATH="$HOME/.local/bin:$PATH" && claude --version'
                ),
                "win32": (
                    "irm https://claude.ai/install.ps1 | iex; "
                    '$env:Path = "$env:USERPROFILE\\.local\\bin;$env:Path"; claude --version'
                ),
            },
        ),
        CapabilitySpec(
            name="Codex CLI",
            kind=CapabilityKind.CODEX_CLI.value,
            latest_version_npm="@openai/codex",
            description="Codex command-line harness.",
            icon="Terminal",
            value_spec=_FOLDER,
            homepage_url="https://openai.com/codex/",
            # OpenAI's standalone installers — NOT `npm i -g @openai/codex`,
            # which needs a Node runtime this machine is assumed not to have.
            # Install dirs read off the scripts themselves: `$HOME/.local/bin`
            # on unix (install.sh `BIN_DIR`), `%LOCALAPPDATA%\Programs\OpenAI\
            # Codex\bin` on Windows (install.ps1 `$defaultVisibleBinDir`).
            install_commands={
                "darwin": (
                    "curl -fsSL https://chatgpt.com/codex/install.sh | sh"
                    ' && export PATH="$HOME/.local/bin:$PATH" && codex --version'
                ),
                "linux": (
                    "curl -fsSL https://chatgpt.com/codex/install.sh | sh"
                    ' && export PATH="$HOME/.local/bin:$PATH" && codex --version'
                ),
                "win32": (
                    "irm https://chatgpt.com/codex/install.ps1 | iex; "
                    '$env:Path = "$env:LOCALAPPDATA\\Programs\\OpenAI\\Codex\\bin;$env:Path"; codex --version'
                ),
            },
        ),
        CapabilitySpec(
            name="Copilot CLI",
            kind=CapabilityKind.COPILOT_CLI.value,
            latest_version_npm="@github/copilot",
            description="GitHub Copilot command-line harness.",
            icon="Terminal",
            value_spec=_FOLDER,
            homepage_url="https://docs.github.com/en/copilot/concepts/agents/about-copilot-cli",
            # GitHub's install script, which lands in `$PREFIX/bin` — `$HOME/
            # .local` for a non-root user, which is what a Flowpad terminal is.
            #
            # Windows is the odd one out: GitHub publishes NO PowerShell
            # installer, only WinGet and npm. WinGet is the lesser evil (it is
            # in-box from Windows 10 1809 via App Installer, where npm implies a
            # whole Node runtime), and it puts `copilot` on PATH itself, so
            # there is no PATH line and no verify tail to append — the shim
            # directory is already on the running shell's PATH.
            install_commands={
                "darwin": (
                    "curl -fsSL https://gh.io/copilot-install | bash"
                    ' && export PATH="$HOME/.local/bin:$PATH" && copilot --version'
                ),
                "linux": (
                    "curl -fsSL https://gh.io/copilot-install | bash"
                    ' && export PATH="$HOME/.local/bin:$PATH" && copilot --version'
                ),
                "win32": "winget install GitHub.Copilot",
            },
        ),
        CapabilitySpec(
            name="OpenCode CLI",
            kind=CapabilityKind.OPENCODE_CLI.value,
            latest_version_npm="opencode-ai",
            description="OpenCode open-source command-line harness.",
            icon="Terminal",
            value_spec=_FOLDER,
            homepage_url="https://opencode.ai/docs/",
            # Installs to its OWN directory — `$HOME/.opencode/bin`, not the
            # `~/.local/bin` the other three share (install script INSTALL_DIR).
            #
            # No Windows entry ON PURPOSE. OpenCode ships no PowerShell
            # installer and no plain download command; every Windows route it
            # documents (Chocolatey, Scoop, npm, mise, Docker) needs a tool
            # installed first, which is exactly the machine this affordance
            # exists for. A missing key hides the button, which is the honest
            # outcome — the homepage link is still there.
            install_commands={
                "darwin": (
                    "curl -fsSL https://opencode.ai/install | bash"
                    ' && export PATH="$HOME/.opencode/bin:$PATH" && opencode --version'
                ),
                "linux": (
                    "curl -fsSL https://opencode.ai/install | bash"
                    ' && export PATH="$HOME/.opencode/bin:$PATH" && opencode --version'
                ),
            },
        ),
        CapabilitySpec(
            name="Deep Agents",
            kind=CapabilityKind.DEEPAGENTS_CLI.value,
            description=(
                "The builtin worker: LangChain's deepagents harness as a Python package beside "
                "FlowPad. Needs no vendor CLI and no account — only an LLM endpoint."
            ),
            icon="Bot",
            value_spec=_FOLDER,
            homepage_url="https://docs.langchain.com/oss/python/deepagents/overview",
            # No ``install_commands``: it is a dependency of FlowPad's own environment, not
            # something a shell one-liner in the user's terminal could put there.
        ),
        CapabilitySpec(
            name="Chrome Authenticated Browsing",
            kind=CapabilityKind.CHROME_AUTHENTICATED.value,
            description="Agent-driven Chrome browsing with authenticated browser state.",
            icon="Globe",
            dependent_capability_kinds=[CapabilityKind.CLAUDE_CLI.value],
            # Its test() drives a REAL Claude agent through a browse-and-report
            # round trip. That is an explicit-verb probe, not a badge refresh.
            sweepable_test=False,
        ),
        CapabilitySpec(
            name="GitHub",
            kind=CapabilityKind.GITHUB.value,
            description="A GitHub connection FlowPad can use — the connected account (OAuth) or the gh CLI.",
            icon="Github",
            homepage_url="https://github.com",
        ),
        CapabilitySpec(
            name="GitHub CLI (gh)",
            kind=CapabilityKind.GITHUB_GH.value,
            description="The GitHub CLI, installed and authenticated.",
            icon="Terminal",
            value_spec=_FOLDER,
            homepage_url="https://cli.github.com",
            install_prompt=GH_INSTALL_PROMPT,
        ),
    ]


class CapabilityRegistry(KindRegistry[CapabilityRunner]):
    """Runners keyed by ``spec.kind`` (every kind is already lowercase — the
    static enum and ``mcp_capability_kind`` both guarantee it — so the shared
    normalize is a no-op here)."""

    def __init__(self) -> None:
        super().__init__("capability")

    def register(self, runner: CapabilityRunner) -> CapabilityRunner:  # type: ignore[override]
        return super().register(runner, runner.spec.kind)

    def kinds(self) -> list[str]:
        """Registration order, not sorted: the summary/UI list follows it
        (harness first, then the CLIs, then connectors, then dynamic MCP)."""
        return list(self._items)

    def worker_type_for_kind(self, kind: str) -> str | None:
        """The worker whose driver serves this kind (None ⇔ not a harness
        CLI). Reads the runner's registration-time worker_type — never parses
        the kind string."""
        return getattr(self.get_or_none(kind), "worker_type", None)

    def runners(self) -> list[CapabilityRunner]:
        return list(self._items.values())

    def specs(self) -> list[CapabilitySpec]:
        return [runner.spec for runner in self.runners()]

    def matching_specs(self, query_kind: str) -> list[CapabilitySpec]:
        return [spec for spec in self.specs() if spec.matches(query_kind)]

    async def test(self, kind: str, *, include_dependencies: bool = True, scope=None) -> CapabilityCheck:
        runner = self.get(kind)
        dependencies: dict[str, CapabilityResult] = {}
        if include_dependencies:
            for dep_kind in runner.spec.dependent_capability_kinds:
                dependencies[dep_kind] = (await self.test(dep_kind, include_dependencies=True, scope=scope)).result
        blocked = [k for k, result in dependencies.items() if not result.available]
        if blocked:
            return CapabilityCheck(
                kind=kind,
                result=CapabilityResult(
                    ok=False,
                    available=False,
                    message=f"Missing dependent capabilities: {', '.join(blocked)}",
                    details={"missing_dependencies": blocked},
                ),
                dependencies=dependencies,
            )
        try:
            result = await runner.test(scope) if scope is not None else await runner.test()
        except Exception as exc:
            # A crashed probe is ERROR (retryable) — distinct from a clean
            # "not available" verdict. Unknown kinds still raise (KeyError
            # from self.get above, before we ever get here).
            logger.warning("capability test for %s crashed: %s", kind, exc)
            result = CapabilityResult(
                ok=False,
                available=False,
                message=f"Capability test failed: {exc}",
                details={"error": str(exc)},
                state=CapabilityState.ERROR.value,
            )
        return CapabilityCheck(kind=kind, result=result, dependencies=dependencies)

    async def setup(self, kind: str, *, scope=None) -> CapabilityCheck:
        runner = self.get(kind)
        return CapabilityCheck(kind=kind, result=await runner.setup(scope))


def _build_default_registry() -> CapabilityRegistry:
    registry = CapabilityRegistry()
    specs = {spec.kind: spec for spec in get_default_capability_specs()}
    registry.register(
        CapabilityReferenceRunner(
            spec=specs[CapabilityKind.HARNESS.value],
            allowed_query=CapabilityKind.HARNESS.value,
        )
    )
    for vendor in VENDORS:
        spec = specs[vendor.capability_kind]
        if vendor.python_module:
            runner: CliCapabilityRunner = PythonModuleCapabilityRunner(
                spec=spec,
                module=vendor.python_module,
                requires=vendor.python_requires,
                worker_type=vendor.worker_type,
            )
        else:
            runner = CliCapabilityRunner(spec=spec, executable=vendor.key, worker_type=vendor.worker_type)
        registry.register(runner)
    registry.register(ChromeAuthenticatedBrowsingRunner(specs[CapabilityKind.CHROME_AUTHENTICATED.value]))
    registry.register(GithubAccountRunner(specs[CapabilityKind.GITHUB.value]))
    registry.register(
        GhCliCapabilityRunner(
            spec=specs[CapabilityKind.GITHUB_GH.value],
            executable="gh",
        )
    )
    return registry


_DEFAULT_REGISTRY: CapabilityRegistry | None = None


def get_capability_registry() -> CapabilityRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = _build_default_registry()
    return _DEFAULT_REGISTRY


def worker_type_for_kind(kind: str) -> str | None:
    """Module-level convenience over the default registry."""
    return get_capability_registry().worker_type_for_kind(kind)
