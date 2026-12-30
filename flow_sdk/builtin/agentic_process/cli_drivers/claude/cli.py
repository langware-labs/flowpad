"""ClaudeAgentOptions — builds Claude Code CLI shell command strings.

Extends AgentOptions with all Claude-specific switches:
session/resume, fork, model, debug, permissions, chrome, worktree, agents.

Auto-injects CLAUDE_PROJECT_DIR from workdir.
"""

from __future__ import annotations

import functools
import logging
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import PROBE_TIMEOUT_SECONDS, _run_cli
from flow_sdk.builtin.agentic_process.cli_drivers.claude.trust import claude_trusts, trust_mounted_dirs
from flow_sdk.builtin.agentic_process.cli_drivers.cli_serialization import (
    quote_shell_arg,
    serialize_json_cli_value,
)
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgentOptions
from flow_sdk.builtin.agentic_process.model_tiers import CLAUDE_MODEL_TIERS
from flow_sdk.builtin.agentic_process.worker_identity import WORKER_IDENTITY_ENV
from flow_sdk.config import PLATFORM_WIN32
from flow_sdk.utils.semver import string2semver

logger = logging.getLogger(__name__)


def _user_instruction_globs() -> list[str]:
    """The machine owner's instruction files under Claude's home, as ``claudeMdExcludes`` takes them."""
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    home = get_instance_settings().claude_home
    return [(home / "CLAUDE.md").as_posix(), (home / "rules" / "**").as_posix()]


#: The first CLI that takes ``--system-prompt-snapshot``; an older one refuses to start with it.
PROMPT_SNAPSHOT_SINCE = (2, 1, 257)


def fresh_instructions_flags(env: Mapping[str, str]) -> list[str]:
    """What makes a resumed conversation use the instructions it is launched with NOW. By default the CLI records the
    system prompt on a conversation's first request and repeats it on every resume, whatever file it is then given.
    Empty on a CLI too old to know the flag. Runs ``claude --version`` once per installed version: call it off the loop.
    """
    executable = shutil.which("claude", path=env.get("PATH"))
    if executable is None:
        return []
    real = os.path.realpath(executable)
    try:
        version = _cli_version(executable, real, os.stat(real).st_mtime_ns)
    except (OSError, subprocess.SubprocessError):  # not remembered: the next turn asks again
        logger.warning("claude --version did not answer; this turn may keep the conversation's first instructions")
        return []
    return ["--system-prompt-snapshot", "off"] if version and version >= PROMPT_SNAPSHOT_SINCE else []


@functools.lru_cache(maxsize=8)
def _cli_version(executable: str, _real: str, _mtime: int) -> tuple[int, int, int] | None:
    found = string2semver(_run_cli([executable, "--version"], os.environ, PROBE_TIMEOUT_SECONDS).stdout)
    return found[:3] if found else None


class ClaudeAgentOptions(AgentOptions):
    """Builds a ``claude`` CLI shell command string for PTY injection.

    All fields map 1-to-1 to CLI flags. The command object is constructed
    at process creation time (or upsert time) with the intent baked in;
    ``open()`` adds runtime env vars via ``add_env()`` before calling
    ``to_shell_string()``.

    Example::

        cmd = ClaudeAgentOptions(session_id="abc-123", resume=True, workdir="/proj")
        cmd.add_env("FLOWPAD_EXECUTION_SCOPE", scope_json)
        shell_str = cmd.to_shell_string()
        # → cd '/proj' && CLAUDE_PROJECT_DIR='/proj' FLOWPAD_EXECUTION_SCOPE='...'
        #   claude --dangerously-skip-permissions --resume 'abc-123'

    Fork example::

        cmd = ClaudeAgentOptions(
            session_id="new-uuid",      # new worker_session_id
            resume=True,
            fork_session_id="src-uuid", # the session being forked from
        )
        # → claude ... --resume 'src-uuid' --fork-session --session-id 'new-uuid'
    """

    # sm/md/lg → haiku/sonnet/opus, applied when emitting the worker command.
    MODEL_TIERS = CLAUDE_MODEL_TIERS

    EXECUTABLE = "claude"
    PROMPT_CHANNEL = "argv"  # claude takes the prompt as a `-- <text>` positional
    SYSTEM_PROMPT_FILE_FLAG = "--append-system-prompt-file"
    EXTENSION_FLAG = "--chrome"
    EXTENSION_ID = "fcoeoabgfenejglbffodgkkbkcdhcgfn"  # Claude in Chrome
    STRICT_MCP_FLAG = "--strict-mcp-config"

    def configure_fork(self, source_session_id: str) -> None:
        self.resume = True
        self.fork_session_id = source_session_id
        self.session_id = mint_uuid()

    def __init__(
        self,
        session_id: str | None = None,
        resume: bool = False,
        fork_session_id: str | None = None,
        model: str | None = None,
        debug: bool = False,
        debug_file: str | None = None,
        permission_mode: str = "bypassPermissions",
        chrome: bool = False,
        worktree: bool = False,
        agents_json: dict | None = None,
        workdir: str | None = None,
        env_vars: dict[str, str] | None = None,
        print_mode: bool = False,
        add_dirs: list[str] | None = None,
        output_format: str | None = None,
        verbose: bool = False,
        effort: str | None = None,
        plugin_dirs: list[str] | None = None,
        settings_json: dict | None = None,
        disallowed_tools: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        ignore_user_instructions: bool = False,
        ignore_user_mcp_servers: bool = False,
        ignore_user_env: bool = False,
    ) -> None:
        super().__init__(workdir=workdir, env_vars=env_vars)
        self.session_id = session_id
        self.resume = resume
        self.fork_session_id = fork_session_id
        self.model = model
        self.debug = debug
        # ``--debug-file`` redirects the debug stream to a path WE own. Two
        # reasons that matters: the CLI's own ``~/.claude/debug/`` is pruned by
        # its ``.last-cleanup`` housekeeping (the log for the incident you want
        # is routinely gone by the time you look), and a redirected debug
        # stream leaves stderr empty — measured 0 bytes — so turning debug on
        # does not flood ``_drain_stderr``'s WARNING logging.
        self.debug_file = debug_file
        self.permission_mode = permission_mode
        self.chrome = chrome
        self.worktree = worktree
        self.agents_json = agents_json
        self.print_mode = print_mode
        self.add_dirs: list[str] = list(add_dirs or [])
        # One of {"text", "json", "stream-json"} or None for CLI default.
        self.output_format = output_format
        # Required by CLI when output_format == "stream-json"; harmless otherwise.
        self.verbose = verbose or output_format == "stream-json"
        # ``--effort {low|medium|high|xhigh|max}`` — caps the parent's
        # reasoning budget. Lower effort means snappier responses, useful for
        # the headless-orchestration path where the parent only needs to
        # dispatch to sub-agents and write a brief wrap-up.
        self.effort = effort
        # Prepared process-local plugins. Launch-only: deliberately excluded
        # from to_json()/from_json() and restart persistence.
        self.plugin_dirs: list[str] = list(plugin_dirs or [])
        # ``--settings <json>`` — an ADDITIONAL settings layer for this process
        # only; the on-disk user/project settings (and the hooks
        # ``claude_settings_sync`` writes there) still apply. Currently carries
        # ``{"language": …}`` so the CLI builds its own ``# Language`` system-prompt
        # section. Launch-only, like ``plugin_dirs``: excluded from
        # to_json()/from_json() so it cannot churn the restart hash.
        self.settings_json = settings_json
        # ``--disallowedTools`` — tool patterns this worker may never run (``Bash(git checkout:*)``),
        # from its agent's ``disallowed_tools``. A deny rule holds even under bypassPermissions,
        # which is the point: an instruction can be ignored, a denied tool cannot be called.
        self.disallowed_tools: list[str] = list(disallowed_tools or [])
        # ``--allowedTools`` — from its agent's ``allowed_tools``: what runs under ``dontAsk``.
        self.allowed_tools: list[str] = list(allowed_tools or [])
        # From its agent's ``ignore_user_instructions``: the owner's user CLAUDE.md and rules are left out
        # (``claudeMdExcludes``). Their settings, hooks and login still apply.
        self.ignore_user_instructions = ignore_user_instructions
        # From its agent's ``cli_options``: the launch carries the session's own MCP servers only, not the
        # owner's (``ProcessAssets._mcp_runtime`` makes it strict). Read off ``cli_config``; no flag of its own.
        self.ignore_user_mcp_servers = ignore_user_mcp_servers
        # From its agent's ``cli_options``: the worker starts with no stored credential and nothing of the backend's
        # environment but what the OS needs (``apply_worker_secret_env``, ``build_worker_spawn_env``). No flag of its own.
        self.ignore_user_env = ignore_user_env

        # Auto-inject CLAUDE_PROJECT_DIR from workdir
        if workdir:
            self.env_vars.setdefault("CLAUDE_PROJECT_DIR", workdir)

    # ------------------------------------------------------------------
    # AgentOptions contract
    # ------------------------------------------------------------------

    def _resolve_binary(self) -> list[str]:
        """The ``claude`` argv prefix — the bare executable name, as the base does.

        Do NOT ``shutil.which`` here: that resolves against THIS process's PATH
        at argv-build time, which on a box where the backend's service PATH
        carries its own ``claude`` (or a developer/CI image with one in
        ``/usr/bin``) bakes an absolute path that is NOT the discovered one, and
        then ``resolve_worker_argv0`` — which exists to pin argv[0] to the
        DISCOVERED bin folder (D02) — can only re-confirm the already-absolute
        path it was handed. Leaving the name bare lets ``resolve_worker_argv0``
        resolve it against the spawn env PATH (discovered folder first), exactly
        as codex/copilot do.

        The win32 ``.cmd``/``.bat`` COMSPEC wrap still needs a resolved path, but
        it must resolve against the same discovered folder. Only win32 ever has a
        ``.cmd``/``.bat`` launcher, so this branch is a no-op elsewhere.
        """
        import sys

        if sys.platform == PLATFORM_WIN32:
            folder = self.env_vars.get("PATH")
            resolved = shutil.which("claude", path=folder) or shutil.which("claude")
            if resolved and resolved.lower().endswith((".cmd", ".bat")):
                comspec = os.environ.get("COMSPEC") or "cmd.exe"
                return [comspec, "/c", resolved]
        return ["claude"]

    def prepare_launch(self, workdir: str | None, dependency_dirs: Sequence[str] = ()) -> None:
        """Claude exits on --worktree in a folder whose workspace trust it has not been given: launch it plainly
        there so its own trust prompt shows (accepting it is the person's step); then Open in Worktree works.
        The folders Flowpad mounts with --add-dir are trusted here, so they never stop the launch; first-run setup,
        the bypass-permissions warning and the auto-mode suggestion stay the person's answers, on the launch card."""
        trust_mounted_dirs(self.add_dirs, dependency_dirs)
        if self.worktree and not claude_trusts(workdir):
            logger.info("claude: %s is not trusted yet, launching without --worktree", workdir)
            self.worktree = False

    def _emit_flags(self) -> list[str]:
        """Claude's argv flags (after the binary, before the ``-- <instruction>``).
        Order is canonical-argv; the shell form re-places ``--add-dir`` below."""
        flags: list[str] = []
        if self.permission_mode == "bypassPermissions":
            flags.append("--dangerously-skip-permissions")
        elif self.permission_mode in ("plan", "default", "acceptEdits", "auto", "dontAsk"):
            # ``plan`` is required for the model to call ``ExitPlanMode``.
            flags.extend(["--permission-mode", self.permission_mode])
        # ``chrome``: a caller that asked for the extension in its persisted options.
        flags.extend(self.extension_flags(extension=self.chrome))
        if self.debug:
            flags.append("--debug")
        if self.debug_file:
            flags.extend(["--debug-file", self.debug_file])
        if self.worktree:
            flags.append("--worktree")
        if self.verbose:
            flags.append("--verbose")
        if self.output_format:
            flags.extend(["--output-format", self.output_format])
        if self.resume and self.session_id:
            if self.fork_session_id:
                # Fork: --resume <source> --fork-session --session-id <new>
                flags.extend(["--resume", self.fork_session_id, "--fork-session", "--session-id", self.session_id])
            else:
                flags.extend(["--resume", self.session_id])
        elif self.session_id:
            flags.extend(["--session-id", self.session_id])
        if self.resolved_model:
            flags.extend(["--model", self.resolved_model])
        if self.effort:
            flags.extend(["--effort", self.effort])
        if self.agents_json:
            flags.extend(["--agents", serialize_json_cli_value(self.agents_json)])
        settings = dict(self.settings_json or {})
        if self.ignore_user_instructions:
            settings["claudeMdExcludes"] = _user_instruction_globs()
        # A session moved to the background (left arrow) runs under Claude's one supervisor per machine, with the
        # environment of the session that started it. Its settings move with it, so they say whose worker it is.
        if identity := {name: self.env_vars[name] for name in WORKER_IDENTITY_ENV if name in self.env_vars}:
            settings["env"] = {**(settings.get("env") or {}), **identity}
        if settings:
            flags.extend(["--settings", serialize_json_cli_value(settings)])
        if self.disallowed_tools:
            flags.extend(["--disallowedTools", ",".join(self.disallowed_tools)])
        if self.allowed_tools:
            flags.extend(["--allowedTools", ",".join(self.allowed_tools)])
        if self.mcp_config_json:
            # Takes a JSON STRING as well as a file path, so nothing is written
            # to disk for a process's attached servers. ``--strict`` always rides
            # with it: without it the process gets this set PLUS ~/.claude.json,
            # and "which servers does this process have" has no answer.
            flags.extend(["--mcp-config", self.mcp_config_json])
        flags.extend(self.strict_mcp_flags())
        for directory in self.plugin_dirs:
            flags.extend(["--plugin-dir", directory])
        if self.print_mode:
            flags.append("-p")
        for d in self.add_dirs:
            flags.extend(["--add-dir", d])
        return flags

    def _render_shell_string(self, platform: str, instruction: str | None) -> str:
        """Shell form of the claude command. The shell ordering differs from argv
        (and between OSes) — a pre-existing claude quirk we reproduce exactly:

        * posix: ``--add-dir`` goes at the very end, AFTER the instruction (the
          CLI registers skills only when add-dir trails the prompt here);
        * win32: ``--add-dir`` stays inline, before ``-p`` and the instruction.

        Both derive from ``_emit_flags`` (the single argv source) — no second
        flag list."""
        p_flag: list[str] = []
        add_dir: list[str] = []
        rest: list[str] = []
        flags = self._emit_flags()
        i = 0
        while i < len(flags):
            if flags[i] == "--add-dir" and i + 1 < len(flags):
                add_dir.extend(flags[i : i + 2])
                i += 2
            elif flags[i] == "-p":
                p_flag.append("-p")
                i += 1
            else:
                rest.append(flags[i])
                i += 1

        # Launch-derived instructions ride the shell form too — the PTY spawn
        # is exactly this string, and the interactive CLI accepts the flag.
        if self.system_prompt_file and self.SYSTEM_PROMPT_FILE_FLAG:
            rest.extend([self.SYSTEM_PROMPT_FILE_FLAG, self.system_prompt_file])

        def quote_all(values: list[str]) -> list[str]:
            return [quote_shell_arg(value, platform) for value in values]

        if platform == "win32":
            return self._build_win32(quote_all(["claude", *rest, *add_dir, *p_flag]), instruction)
        cmd = self._build_posix(quote_all(["claude", *rest, *p_flag]), instruction)
        if add_dir:
            cmd += " " + " ".join(quote_all(add_dir))
        return cmd

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    # ── Serialisation ───────────────────────────────────────────────────────
    # The base AgentOptions.to_json / from_json do the work; this is the whole
    # declaration of this vendor's wire shape. Key names and value types are
    # frozen — see tests/unit/test_agent_options_serialization_golden.py.

    WORKER_TYPE = "claude"
    SERIALIZED_FIELDS = (
        "session_id",
        "resume",
        "fork_session_id",
        "model",
        "debug",
        "debug_file",
        "permission_mode",
        "chrome",
        "worktree",
        "agents_json",
        "print_mode",
        "add_dirs",
        "output_format",
        "verbose",
        "effort",
    )
    SPARSE_FIELDS = ("disallowed_tools", "allowed_tools", "ignore_user_instructions", "ignore_user_mcp_servers", "ignore_user_env")
    _COERCE = {
        "resume": bool,
        "debug": bool,
        "chrome": bool,
        "worktree": bool,
        "print_mode": bool,
        "verbose": bool,
        "add_dirs": lambda v: list(v or []),
        "disallowed_tools": lambda v: list(v or []),
        "allowed_tools": lambda v: list(v or []),
        "ignore_user_instructions": bool,
        "ignore_user_mcp_servers": bool,
        "ignore_user_env": bool,
    }


#: The options class ``factory`` builds for this vendor.
AGENT_OPTIONS = ClaudeAgentOptions
