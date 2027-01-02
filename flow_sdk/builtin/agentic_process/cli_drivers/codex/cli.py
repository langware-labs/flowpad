"""CodexAgentOptions — builds OpenAI Codex CLI shell command strings.

Mirrors the shape of ``ClaudeAgentOptions`` for the ``codex exec`` non-interactive
path. The codex worker runs ``codex exec --json`` per turn; the JSON event
stream is what gets converted to FlowData.

Notes on flag mapping:
- ``--cd <workdir>``                       → workdir
- ``--add-dir <dir>`` (repeatable)         → add_dirs (a session that asks: ``_folder_flags``)
- ``--skip-git-repo-check``                → allow workdirs outside git repositories
- ``--dangerously-bypass-approvals-and-sandbox`` → permission_mode == "bypassPermissions"
- ``--ephemeral``                          → don't persist codex's own session JSONL
                                              (we keep our own transcript file)
- ``--json``                               → emit JSONL events to stdout
- ``-m <model>``                           → model
- ``-c model_reasoning_effort=<value>``    → effort

Logger namespace: ``flow_sdk.builtin.agentic_process.cli_drivers.codex.cli`` so codex-CLI log
lines are easy to filter independently of the Claude CLI lines.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from flow_sdk.builtin.agentic_process.cli_drivers.cli_serialization import serialize_toml_cli_value
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    AgentOptions,
    hide_flowpad_interpreter,
    insert_capability_path_dir,
    worker_bin_folder,
)

logger = logging.getLogger(__name__)


class CodexAgentOptions(AgentOptions):
    """Builds a ``codex exec`` shell command string.

    The intent is parity with ``ClaudeAgentOptions`` so that the ``cmd_line``
    property on AgenticProcess returns something inspectable for codex too
    (the ``test_agentic_process_clock_agent`` test asserts on ``cmd_line``).
    """

    def __init__(
        self,
        session_id: str | None = None,
        resume: bool = False,
        model: str | None = None,
        permission_mode: str = "bypassPermissions",
        skill_names: list[str] | None = None,
        workdir: str | None = None,
        env_vars: dict[str, str] | None = None,
        add_dirs: list[str] | None = None,
        json_stream: bool = True,
        ephemeral: bool = True,
        bypass_hook_trust: bool = False,
        fork_session_id: str | None = None,
        effort: str | None = None,
    ) -> None:
        super().__init__(workdir=workdir, env_vars=env_vars)
        self.session_id = session_id
        self.fork_session_id = fork_session_id
        self.resume = resume
        self.model = model
        self.effort = effort
        self.permission_mode = permission_mode
        # Codex doesn't support per-process inline agents the way Claude does.
        # We track skill names that the worker has materialized into ~/.codex/skills/
        # so the ``cmd_line`` representation reflects which skills are wired up.
        self.skill_names: list[str] = list(skill_names or [])
        self.add_dirs: list[str] = list(add_dirs or [])
        self.json_stream = json_stream
        self.ephemeral = ephemeral
        self.developer_instructions: str | None = None
        # `-c key=val` overrides for API-key auth (the OpenRouter provider block).
        # Derived per-spawn from the harness Capability — excluded from to_json /
        # the restart hash, same as fork/resume.
        self.extra_config_overrides: list[tuple[str, Any]] = []
        # Allows process-scoped command hooks for this launch only. Deliberately
        # absent from ``to_json`` / ``from_json`` so trust is never persisted.
        self.bypass_hook_trust = bypass_hook_trust
        # Reads the folders the user's own Codex settings let it write to, or None when they use a permission
        # profile. Set for a session that asks, and called only when its command is written (``_folder_flags``).
        self.user_writable_roots: Callable[[], list[str] | None] | None = None

    EXECUTABLE = "codex"

    @property
    def PROMPT_CHANNEL(self) -> str:
        """Interactive launches take argv; headless exec reads the stdin sentinel."""
        return "stdin" if self.json_stream else "argv"

    def configure_fork(self, source_session_id: str) -> None:
        if self.json_stream:
            raise NotImplementedError("Codex session forks require an interactive terminal")
        self.session_id = None  # Codex allocates the child's native session identity.
        self.resume = False
        self.fork_session_id = source_session_id

    def _common_tail(self) -> list[str]:
        """Flags shared by both transports: cwd, model, add-dirs, resume."""
        tail: list[str] = []
        if self.workdir:
            tail.extend(["-C", self.workdir])
        if self.resolved_model:
            tail.extend(["-m", self.resolved_model])
        resuming = bool(self.resume and self.session_id) and not self.fork_session_id
        # An interactive resume or fork names no folders: codex 0.178.0 exits with "Cannot
        # confirm --add-dir in the current workspace before resuming" / "Cannot verify custom
        # rules or additional directories when forking a saved thread", and the saved session
        # already records its own.
        if self.json_stream or not (resuming or self.fork_session_id):
            tail.extend(self._folder_flags())
        if self.fork_session_id:
            tail.extend(["fork", self.fork_session_id])
        elif resuming:
            tail.extend(["resume", self.session_id])  # positional subcommand, not a flag
        return tail

    def _folder_flags(self) -> list[str]:
        """The folders it may write to beside its own.

        A terminal session that asks gets them as a setting: codex 0.180.0 exits on ``--add-dir`` while the
        session is read-only, as it is in a folder it does not know yet, before it can ask to trust it. The
        setting waits until writing is allowed. It replaces the user's own list, so that goes with it.
        """
        if self.add_dirs and self.user_writable_roots and (theirs := self.user_writable_roots()) is not None:
            roots = list(dict.fromkeys([*theirs, *self.add_dirs]))
            return ["-c", f"sandbox_workspace_write.writable_roots={serialize_toml_cli_value(roots)}"]
        return [flag for folder in self.add_dirs for flag in ("--add-dir", folder)]

    def _developer_instruction_flags(self) -> list[str]:
        if not self.developer_instructions:
            return []
        value = serialize_toml_cli_value(self.developer_instructions)
        return ["-c", f"developer_instructions={value}"]

    def _interactive_trust_flags(self) -> list[str]:
        """Trust the injected-input target only when full access was requested."""
        if self.permission_mode != "bypassPermissions" or not self.workdir:
            return []

        # The interactive directory-trust prompt consumes Flowpad's first
        # programmatic submission. Keep this override process-local and aligned
        # with the caller's explicit full-access permission choice. Codex
        # splits ``-c`` keys literally on dots, so a path cannot safely be a
        # dotted key segment. Supply the exact project path as TOML data in an
        # inline table instead. Match Codex's own lookup by canonicalizing an
        # existing workdir, while retaining the original path if that fails.
        try:
            workdir = str(Path(self.workdir).resolve(strict=True))
        except OSError:
            workdir = self.workdir
        projects = {workdir: {"trust_level": "trusted"}}
        return ["-c", f"projects={serialize_toml_cli_value(projects)}"]

    def _interactive_update_flags(self) -> list[str]:
        """Keep Codex's startup updater out of automation-owned PTYs.

        A pending update otherwise replaces the composer with an interactive
        install/skip screen. Flowpad must never submit a user turn into that
        interstitial, and a process-local ``-c`` override avoids mutating the
        user's global Codex configuration.
        """
        return ["-c", "check_for_update_on_startup=false"]

    def _permission_announcement_flags(self) -> list[str]:
        """Have Codex announce a permission prompt in its terminal (``CodexDriver.pty_permission_pattern``).

        Its record shows only a running command. Its ``PermissionRequest`` hook would need
        ``--dangerously-bypass-hook-trust``, which also runs a project's own unapproved hooks.
        """
        if self.permission_mode == "bypassPermissions":
            return []
        return [
            "-c", 'tui.notifications=["approval-requested"]',
            "-c", 'tui.notification_method="osc9"',
            "-c", 'tui.notification_condition="always"',
        ]

    def _extra_config_override_flags(self) -> list[str]:
        """Explicit effort supersedes the provider fallback. With neither, Codex decides."""
        overrides = self.extra_config_overrides
        if self.effort:
            overrides = [(key, value) for key, value in overrides if key != "model_reasoning_effort"]
            overrides.append(("model_reasoning_effort", self.effort))
        flags: list[str] = []
        for key, value in overrides:
            flags.extend(["-c", f"{key}={serialize_toml_cli_value(value)}"])
        return flags

    def _shell_path_flags(self) -> list[str]:
        """Hand codex the worker PATH as ITS shell setting, so the pinned ``flow`` stays first.

        Codex does not run a command with the PATH it was spawned with: it rebuilds one from the
        user's shell startup files (a replayed snapshot, or a login shell), and whatever those
        prepend — pyenv shims, a system Python — lands in front of the pin from
        :func:`flow_cli_env_path`. ``shell_environment_policy.set`` is applied to the command's
        environment by codex itself; ``allow_login_shell=false`` closes the fallback where a
        login shell re-runs the startup files on top of it.

        The value is the PATH the worker is spawned with, not the options' own: both transports
        put the codex bin folder behind the pin after this argv is built (see
        :func:`build_worker_spawn_env`). Empty when the worker env carries no pin.
        """
        path = self.env_vars.get("PATH")
        if not path:
            return []
        folder = worker_bin_folder("codex")
        if folder:
            path = insert_capability_path_dir(folder, path)
        path = hide_flowpad_interpreter({**self.env_vars, "PATH": path})["PATH"]
        return [
            "-c",
            f"shell_environment_policy.set.PATH={serialize_toml_cli_value(path)}",
            "-c",
            "allow_login_shell=false",
        ]

    def _emit_flags(self) -> list[str]:
        """argv after ``codex``. Two shapes keyed on ``json_stream``:
          * True (default) → ``exec … --json … -`` headless, prompt over stdin;
          * False → bare interactive TUI flags (PTY-attached visible tab).
        Both end with the shared :meth:`_common_tail`.
        """
        bypass = ["--dangerously-bypass-approvals-and-sandbox"] if self.permission_mode == "bypassPermissions" else []
        hook_trust = ["--dangerously-bypass-hook-trust"] if self.bypass_hook_trust else []
        dev_flags = self._developer_instruction_flags()
        cfg_overrides = self._extra_config_override_flags() + self._shell_path_flags()
        if not self.json_stream:
            return (
                hook_trust
                + bypass
                + self._interactive_update_flags()
                + self._interactive_trust_flags()
                + self._permission_announcement_flags()
                + cfg_overrides
                + dev_flags
                + self._common_tail()
            )

        head = ["exec", "--skip-git-repo-check", *hook_trust, *bypass]
        if self.ephemeral:
            head.append("--ephemeral")
        head.append("--json")
        head.extend(cfg_overrides)
        return head + dev_flags + self._common_tail() + ["-"]  # trailing "-" → codex reads prompt from stdin

    # ── Serialisation ───────────────────────────────────────────────────────
    # The base AgentOptions.to_json / from_json do the work; this is the whole
    # declaration of this vendor's wire shape. Key names and value types are
    # frozen — see tests/unit/test_agent_options_serialization_golden.py.

    SPARSE_FIELDS = ("fork_session_id", "effort")
    WORKER_TYPE = "codex"
    SERIALIZED_FIELDS = (
        "session_id",
        "resume",
        "model",
        "permission_mode",
        "skill_names",
        "add_dirs",
        "json_stream",
        "ephemeral",
    )
    _COERCE = {
        "resume": bool,
        "json_stream": bool,
        "ephemeral": bool,
        "skill_names": lambda v: list(v or []),
        "add_dirs": lambda v: list(v or []),
    }


#: The options class ``factory`` builds for this vendor.
AGENT_OPTIONS = CodexAgentOptions
