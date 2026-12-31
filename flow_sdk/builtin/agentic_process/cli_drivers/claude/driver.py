"""Claude Code WorkerDriver — vendor glue for the AgenticProcess driver layer.

Concentrates everything previously expressed as ``if worker_type == CLAUDE_CODE``
in ``AgenticProcess`` so the entity stays vendor-pure: cli_options building,
headless print-mode turn execution (``claude -p stream-json``), transcript
location, history loading, and the prompt-composition compatibility hook.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence
from uuid import uuid4

import psutil

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.assets.directory import AssetDir
from flow_sdk.assets.frontmatter_check import WRITE_TOOLS as FRONTMATTER_WRITE_TOOLS
from flow_sdk.builtin.agent_hook import HookEventType
from flow_sdk.builtin.agentic_process.cli_drivers.claude import launch_screen
from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.claude.goal import goal_met
from flow_sdk.builtin.agentic_process.cli_drivers.claude.person_tasks import person_task_ids
from flow_sdk.builtin.agentic_process.cli_drivers.claude.session_history import (
    get_session_jsonl_path,
)
from flow_sdk.builtin.agentic_process.cli_drivers.claude.session_history import (
    load_session_history as _claude_load_session_history,
)
from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import (
    ClaudeCLIStreamWorker,
)
from flow_sdk.builtin.agentic_process.cli_drivers.claude.teammates import idle_teammates
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    AgenticContext,
    AgentOptions,
    DeviceLoginSpec,
    ProcessHookRuntime,
    ProcessMcpRuntime,
    WorkerAuthResult,
    WorkerSpawnError,
    apply_worker_env,
    apply_worker_secret_env,
    restart_payload_from_cli_options,
    run_worker_auth_probe,
)
from flow_sdk.builtin.agentic_process.cli_drivers.current_model import latest_model, observe_model
from flow_sdk.builtin.agentic_process.cli_drivers.headless_turn import run_headless_turn
from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import (
    to_mcp_config_json,
)
from flow_sdk.builtin.agentic_process.model_tiers import CLAUDE_CLI_ALIASES
from flow_sdk.builtin.agentic_process.process_hooks import (
    build_canonical_hook_data,
    build_process_hook_snapshot,
    normalize_process_hook_events,
)
from flow_sdk.builtin.agentic_process.worker_identity import MARKER_ENV
from flow_sdk.builtin.flowpad_runner_wrapper import get_installed_flow_invocation
from flow_sdk.builtin.hooks.capabilities import PROCESS_EVENTS, settings_file_scopes
from flow_sdk.builtin.hooks.types import (
    AgentHookResponse,
    BlockResponse,
    ContextResponse,
    HookCapabilities,
    HookCapability,
    HookOutcome,
    HookScope,
    PermissionResponse,
)
from flow_sdk.core.flow.models.webhook_flow_data import AgentHookData
from flow_sdk.flowpad_types.vendors import vendor_for
from flow_sdk.instance_settings import ENV_FLOW_INSTANCE
from flow_sdk.instance_settings.runtime import get_assigned_compute_node
from flow_sdk.instances.atomic import read_json
from flow_sdk.responses.response import ApiFailResponse
from flow_sdk.transcript_analyzer import (
    TranscriptDescriptor,
    TranscriptFormat,
    TranscriptSource,
)
from flow_sdk.transcript_analyzer.worker_status import USER_INPUT_TOOLS, WorkerStatus, _tail_status

VENDOR = vendor_for("claude")

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
    from flow_sdk.responses.response import ApiResponse
    from flow_sdk.schema.data_spec.mcp_spec import McpSpec

logger = logging.getLogger(__name__)

#: ``claude -p`` ends background tasks (a Monitor, a background shell) this many ms after the
#: answer; ``0`` waits for them. Must ride the turn's own env: the inherited ``CLAUDE_CODE_*``
#: variables are stripped from the spawn env (``claude_env.without_inherited_claude_session``).
BACKGROUND_WAIT_ENV = "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"

_PROCESS_HOOK_PLUGIN = Path(".flowpad/plugins/claude/flowpad-process-hooks")
_CANONICAL_FIELDS = (
    "hook_event_name",
    "prompt",
    "session_id",
    "cwd",
    "transcript_path",
    "source",
    "reason",
)
# Module-level cache of in-flight workers (looked up for cancel-prompt).
# Shared with the codex driver via ``AgenticProcess._PROMPT_WORKERS`` —
# the entity owns the dict, drivers just register/deregister.


#: Events whose handler STDOUT Claude reads back. ``SessionEnd`` is absent —
#: Claude defines no output shape for it (see ``hook_events.py``), so a decision
#: there would be silently discarded, which is worse than refusing it.
_RESPONSE_EVENTS = frozenset({HookEventType.USER_PROMPT_SUBMIT, HookEventType.SESSION_START})

#: Claude is the only harness with both halves: a settings file it discovers at
#: three scopes, and a plugin directory we hand over at launch.
#: Claude's process hooks also carry ``PreToolUse``, projected ONLY for the tools
#: that block on the user (``USER_INPUT_TOOLS``): Claude may hold such a call out
#: of its transcript until it is answered, so the hook is how Flowpad learns a
#: question is waiting (``AgenticProcess.on_hook``).
#: ``Stop`` carries the worker's own list of background work still running
#: (``background_tasks``), which is how a turn that ended is told from a session
#: that is done (``AgenticProcess._note_background_tasks``).
_PROCESS_EVENTS = PROCESS_EVENTS | {HookEventType.PRE_TOOL_USE, HookEventType.STOP}
_PRE_TOOL_USE_MATCHER = "|".join(sorted(USER_INPUT_TOOLS))

#: Hooks added to every process-hook plugin, beside its configured events. Local
#: commands — no backend round trip. The frontmatter check hands a YAML error
#: in a skill/agent/command header the agent just wrote back to the model.
_BUILTIN_HOOKS: tuple[tuple[HookEventType, dict[str, Any]], ...] = (
    (
        HookEventType.POST_TOOL_USE,
        {
            "matcher": "|".join(FRONTMATTER_WRITE_TOOLS),
            "hooks": [
                {
                    "args": ["-m", "flow_sdk.assets.frontmatter_check"],
                    "command": sys.executable,
                    "type": "command",
                }
            ],
        },
    ),
)

#: Added for an app launch only — the surface that gets ``common_ui.md``'s language
#: rule. Repeats that rule beside each user message (``reply_language_hook.py``).
_APP_LAUNCH_HOOKS: tuple[tuple[HookEventType, dict[str, Any]], ...] = (
    (
        HookEventType.USER_PROMPT_SUBMIT,
        {
            "hooks": [
                {
                    "args": ["-m", "flow_sdk.i18n.reply_language_hook"],
                    "command": sys.executable,
                    "type": "command",
                }
            ],
        },
    ),
)

_HOOK_CAPABILITIES: "HookCapabilities" = {
    **settings_file_scopes(),
    HookScope.PROCESS: HookCapability(events=_PROCESS_EVENTS, response_events=_RESPONSE_EVENTS),
}


def _assistant_model(event: dict) -> str | None:
    message = event.get("message")
    if event.get("type") != "assistant" or event.get("isSidechain") or not isinstance(message, dict):
        return None
    model = message.get("model")
    return model if model != "<synthetic>" else None


def _configured_model(process: "AgenticProcess") -> str | None:
    from flow_sdk.instance_settings import get_instance_settings

    settings = get_instance_settings()
    env = (process.cli_config or {}).get("env_vars") or {}
    model = env.get("ANTHROPIC_MODEL", os.environ.get("ANTHROPIC_MODEL"))
    if model:
        return model
    paths = [settings.claude_managed_settings_path]
    if process.workdir:
        project = Path(process.workdir) / ".claude"
        paths.extend([project / "settings.local.json", project / "settings.json"])
    paths.append(settings.claude_settings_json_path)
    for path in paths:
        config = read_json(path)
        if model := (config.get("env") or {}).get("ANTHROPIC_MODEL") or config.get("model"):
            return model
    return None


async def _fill_resolved_model_slug(process: "AgenticProcess", transcript: Path | None) -> None:
    """``process.resolved_model_slug`` from Claude's own transcript, when nothing else named it.

    An API-key or endpoint run is stamped before spawn (``build_worker_env``); a DEVICE login
    (Claude's own subscription) never is, because Flowpad does not pick the model — Claude does.
    The transcript's last assistant entry names the model that actually answered. Only an EMPTY
    slug is filled: a pre-spawn stamp is the endpoint's own slug, which the transcript's bare model
    name must not overwrite. ``<synthetic>`` entries are Claude's placeholders, not a model.
    """
    if process.resolved_model_slug or transcript is None:
        return
    model = await asyncio.to_thread(latest_model, transcript, _assistant_model)
    if model:
        process.resolved_model_slug = model
        try:
            await process.save()
        except Exception:
            logger.exception("ClaudeDriver: failed to record resolved_model_slug for %s", process.id)


def _running_worker(path: Path) -> tuple[psutil.Process | None, dict]:
    """The worker of a ``sessions/<pid>.json`` and what it says there; nothing when it is gone or its pid was reused."""
    try:
        worker = psutil.Process(int(path.stem))
        if path.stat().st_mtime >= worker.create_time():
            return worker, read_json(path)
    except (OSError, ValueError, psutil.Error):
        pass
    return None, {}


def _settings_env(flags: list[str]) -> dict:
    """The environment in the ``--settings`` of a worker's launch flags."""
    try:
        return json.loads(flags[flags.index("--settings") + 1])["env"]
    except (ValueError, IndexError, KeyError, TypeError):
        return {}


def _holds_conversation(session_id: str) -> bool:
    """Whether the session's file has a message. One just moved to the background has only its title there
    until the next message, and Claude cannot resume it: the session it left is still the whole record."""
    path = get_session_jsonl_path(session_id)
    if path is None:
        return False
    with path.open(encoding="utf-8", errors="replace") as lines:
        return any('"type":"user"' in line for line in lines)


def _continued_in(session_id: str) -> str | None:
    """The session Claude continued ``session_id`` in, while nothing was said in the old one since."""
    path, moved = get_session_jsonl_path(session_id), None
    if path is None:
        return None
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if line.startswith('{"type":"continued-in"'):
                moved = json.loads(line).get("continuedInSessionId")
            elif moved and '"type":"user"' in line:
                moved = None
    return moved


class ClaudeDriver:
    """Vendor glue for Claude Code. Implements the ``WorkerDriver`` Protocol."""

    def prepare_instruction_assets(self, assets: "AssetDir", instructions: str) -> "Path | None":
        from flow_sdk.assets.instruction_projection import project_instructions

        return project_instructions(assets, instructions)

    name = VENDOR.key
    supports_process_hooks = True
    process_hooks_use_assets = True
    preassign_interactive_session_id = True
    #: The worker can run a subagent itself (``--agents`` → Claude's Agent tool). A vendor without
    #: it gets its embedded agents as prompt text; a Chief of Staff on it delegates through tasks.
    spawns_subagents = True
    # Claude Code reads a single ``text + "\r"`` write as a paste with an invisible CR, which blocks submit
    # until a second Enter. So send the text, settle, then a discrete Enter.
    pty_submits_on_paste = False
    pty_shell_escape = "!"
    # Real Claude Code PTY captures expose two grounded blank-composer frames:
    # a fresh boot paints the rotating ``Try "…"`` placeholder (2.1.207+),
    # while a resumed session can paint a bare prompt followed immediately by
    # the composer rule (2.1.220+). The welcome banner and echoed user prompts
    # match neither form, so they cannot release typed delivery prematurely.
    # Accept either the regular or non-breaking space Claude paints after the
    # prompt glyph. The rule sits on the NEXT row: 2.1.220 moves there with a
    # cursor-down (stripped to nothing), 2.1.280's full resume repaint with a
    # real ``\r\r\n`` — so one line break may separate the two.
    pty_composer_ready_pattern = re.compile(r'❯[ \t\u00a0]+(?:Try "|\n?─{3,})')
    pins_resume_cwd = True  # pins CLAUDE_PROJECT_DIR + workdir to the source session's cwd
    launch_screen = launch_screen  # blocking launch prompts, refused credentials, the card's fixes

    # ── CLI shape ────────────────────────────────────────────────────────────

    @staticmethod
    def pty_turn_complete(entry: "Any", *, active_turn_id: str | None) -> bool:  # noqa: ARG004
        """Claude records a ``turn_duration`` system row after its
        assistant/stop hooks — that row IS the end of the PTY turn."""
        return getattr(entry, "subtype", "") == "turn_duration"

    async def get_current_model(self, process: "AgenticProcess") -> str | None:
        return await observe_model(
            process,
            lambda: latest_model(self.transcript_path(process), _assistant_model, process=process),
            lambda: _configured_model(process),
        )

    def model_after_endpoint(self, process: "AgenticProcess", model: str | None) -> str | None:
        """A resumed Claude session restores its own last model, and after a budget that is the endpoint's
        name (``anthropic/claude-opus-5.5``), which the login refuses. Named by its family instead."""
        path = self.transcript_path(process) if process.session_id else None
        last = model or latest_model(path, _assistant_model, full=True)
        if not last or not set("/.@") & set(last):  # Anthropic's own names have none of these
            return None
        return next((alias for alias in CLAUDE_CLI_ALIASES if alias in last), "default")

    def cli_options(self, process: "AgenticProcess") -> ClaudeAgentOptions:
        """Build a Claude CLI command for ``process``.

        Injects ``--add-dir`` for the Flowpad Assistant project (so SDK-shipped
        skills / agents are discoverable) plus any ``additional_dirs``;
        registers embedded sub-agents via ``--agents``; sets ``CLAUDE_PROJECT_DIR``
        env from the workdir.

        The Flowpad Assistant mount is gated by ``process.assistant_enabled`` —
        the per-process ``load_flowpad_assistant`` flag, falling back to the
        global ``ServiceConfig.load_flowpad_assistant``. Set the flag (e.g.
        ``process.enable_assistant()``) to override per process; ``None`` keeps
        the global default.
        """
        cmd = ClaudeAgentOptions.from_json(process.cli_config)
        cmd.session_id = process.session_id
        cmd.workdir = process.workdir
        if cmd.session_id and self.transcript_path(process) is not None:
            cmd.resume = True
            cmd.fork_session_id = None
        # A terminal opened from a chat keeps the chat's ``cli_config``. Its stream-json output, and the
        # ``--verbose`` that comes with it, would print every tool's full output there. Headless turns are
        # unaffected: ``ClaudeCLIStreamWorker`` always sets both.
        if process.pty_mode and cmd.output_format == "stream-json":
            cmd.output_format = None
            cmd.verbose = False
        if cmd.workdir:
            cmd.env_vars.setdefault("CLAUDE_PROJECT_DIR", cmd.workdir)
        cmd.add_dirs = process.resolved_add_dirs
        agents_json = process.get_agents_json()
        if agents_json:
            cmd.agents_json = agents_json
        # Pin the host terminal's palette. Claude paints in truecolor (Flowpad
        # sets COLORTERM=truecolor), so none of its foregrounds are ANSI-indexed
        # and swapping xterm's 16-slot theme host-side recolors nothing — the RGB
        # values come from Claude's own theme setting, read once at launch. Left
        # unset, a worker in a light terminal inherits the user's global (usually
        # dark) theme and paints #999999/#b1b9f9 on white. ``--settings`` is a
        # per-process layer, so this never touches ~/.claude/settings.json.
        # How a theme reaches a given CLI is that vendor's business: Claude has a
        # first-class ``theme`` setting; codex/copilot/opencode are unaddressed.
        if process.terminal_theme:
            cmd.settings_json = {**(cmd.settings_json or {}), "theme": process.terminal_theme}
        return cmd

    def restart_snapshot(
        self,
        process: "AgenticProcess",
        options: AgentOptions,
    ) -> dict:
        return restart_payload_from_cli_options(options)

    def process_hook_snapshot(self, events: Sequence[HookEventType]) -> dict[str, Any]:
        return build_process_hook_snapshot(events, provider=self.name, supported=_PROCESS_EVENTS)

    def hook_capabilities(self) -> "HookCapabilities":
        return dict(_HOOK_CAPABILITIES)

    def prepare_process_hooks(
        self,
        assets: AssetDir,
        process_id: str,
        events: Sequence[HookEventType],
        *,
        app_launch: bool = False,
    ) -> ProcessHookRuntime:
        normalized = normalize_process_hook_events(events, provider=self.name, supported=_PROCESS_EVENTS)
        if not normalized and not app_launch:
            assets.remove(_PROCESS_HOOK_PLUGIN)
            return ProcessHookRuntime()
        if not is_valid_entity_id(process_id):
            raise ValueError(f"Invalid agentic process id: {process_id!r}")

        command, prefix_args = get_installed_flow_invocation()

        def _handler(event: HookEventType) -> dict[str, Any]:
            """One handler per event.

            ``--wait-for-response`` is added ONLY for events whose stdout Claude
            reads. It makes the CLI block on a backend round trip, so paying it
            for a fire-and-forget event would be pure latency on every hook.
            """
            args = [*prefix_args, "hooks", "report", "--process-id", process_id]
            if event in _RESPONSE_EVENTS:
                args.append("--wait-for-response")
            return {"args": args, "command": command, "type": "command"}

        hooks = {
            "description": "Flowpad process-scoped hooks",
            "hooks": {
                event.value: [
                    {"matcher": _PRE_TOOL_USE_MATCHER, "hooks": [_handler(event)]}
                    if event is HookEventType.PRE_TOOL_USE
                    else {"hooks": [_handler(event)]}
                ]
                for event in normalized
            },
        }
        for event, entry in (*_BUILTIN_HOOKS, *(_APP_LAUNCH_HOOKS if app_launch else ())):
            hooks["hooks"].setdefault(event.value, []).append(entry)
        manifest = {
            "author": {"name": "Flowpad"},
            "description": "Flowpad process-scoped hooks",
            "name": "flowpad-process-hooks",
            "version": "1.0.0",
        }

        assets.remove(_PROCESS_HOOK_PLUGIN)
        plugin = assets.subdir(_PROCESS_HOOK_PLUGIN)
        plugin.load_asset(
            ".claude-plugin/plugin.json",
            content=json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
        plugin.load_asset(
            "hooks/hooks.json",
            content=json.dumps(hooks, indent=2, sort_keys=True) + "\n",
        )
        return ProcessHookRuntime(plugin_dirs=(str(plugin.os_path),))

    # ── Per-process MCP ──────────────────────────────────────────────────
    supports_process_mcp = True

    def prepare_process_mcp(self, specs: "Sequence[McpSpec]") -> ProcessMcpRuntime:
        """``--mcp-config <json>`` + ``--strict-mcp-config``.

        ``--mcp-config`` accepts a JSON string as well as a file path, so this
        writes nothing to disk. ``strict`` is on whenever the process has an
        attached set: without it the worker gets this set PLUS everything in
        ``~/.claude.json``, and "which MCP servers does this process have"
        stops having an answer.
        """
        if not specs:
            return ProcessMcpRuntime()
        return ProcessMcpRuntime(mcp_config_json=to_mcp_config_json(specs))

    def normalize_process_hook_data(
        self,
        process_id: str,
        raw_hook_data: dict[str, Any],
    ) -> AgentHookData:
        return build_canonical_hook_data(process_id, raw_hook_data, fields=_CANONICAL_FIELDS)

    def render_hook_response(
        self,
        event: HookEventType,
        response: "AgentHookResponse",
    ) -> HookOutcome:
        """Render a typed answer into Claude's hook-output JSON.

        Shapes come from Claude's documented hook outputs: ``hookSpecificOutput``
        carries per-event fields, while ``decision``/``reason`` sit at the top
        level. See ``setup_cmd/claude_code_setup/hook_events.py`` for the models.

        Always exit 0. Claude reads a decision straight out of stdout JSON, so
        the exit-2 blocking channel buys nothing here — and a stray non-zero
        would block the turn.
        """
        if event not in _RESPONSE_EVENTS:
            raise NotImplementedError(
                f"claude reads no hook output for {event.value} — a decision there would be discarded"
            )

        if isinstance(response, ContextResponse):
            if response.block:
                return HookOutcome(stdout={"decision": "block", "reason": response.reason})
            if not response.additional_context:
                return HookOutcome()
            return HookOutcome(
                stdout={
                    "hookSpecificOutput": {
                        "hookEventName": event.value,
                        "additionalContext": response.additional_context,
                    }
                }
            )
        if isinstance(response, BlockResponse):
            if not response.block:
                return HookOutcome()
            return HookOutcome(stdout={"decision": "block", "reason": response.reason})
        if isinstance(response, PermissionResponse):
            return HookOutcome(
                stdout={
                    "hookSpecificOutput": {
                        "hookEventName": event.value,
                        "permissionDecision": str(response.behavior),
                        "permissionDecisionReason": response.reason,
                    }
                }
            )
        raise NotImplementedError(f"unrenderable hook response: {type(response).__name__}")

    # ── Per-turn execution ───────────────────────────────────────────────────

    async def headless_prompt(
        self,
        process: "AgenticProcess",
        instruction: str,
    ) -> "ApiResponse":
        """Headless ``claude -p stream-json`` execution for invisible processes.

        Spawns ``ClaudeCLIStreamWorker``, captures the session_id emitted in
        the first ``system:init`` event onto ``process.session_id``, and writes
        the standard JSONL transcript to
        ``~/.claude/projects/<encoded-cwd>/<session-id>.jsonl``.

        ``-p`` mode keeps Claude iterating until ``end_turn``, which is
        required for multi-step prompts (the legacy PTY path forces single-tool
        turns).
        """
        try:
            await process.get_project()
        except Exception:
            logger.debug("ClaudeDriver.headless_prompt: get_project failed", exc_info=True)
        process_assets = await process.prepare_process_assets()
        if not process.workdir:
            return ApiFailResponse(message="claude print prompt: workdir is not set")

        # Eagerly assign a session_id so ``is_ready_for_input`` flips to False
        # before the worker writes its first JSONL entry — matches the
        # behaviour the legacy PTY path provides via ``start()``.
        if not process.session_id:
            process.session_id = str(uuid4())

        cli_cfg = process.cli_config or {}
        # Multi-turn: if the session already wrote a transcript on a prior
        # turn, ``--session-id`` would error ("session already exists") so we
        # have to flip into ``--resume`` mode. ``cli_config["resume"]`` honours
        # explicit caller intent; the transcript check covers in-process
        # multi-turn against the same entity.
        is_resume = bool(cli_cfg.get("resume")) or self.transcript_path(process) is not None
        # Fork: caller asked to branch off ``fork_session_id`` into a new
        # session-id (cli_options sets ``cmd.fork_session_id``). When present,
        # we resume from the source and tell the worker to fork; the new
        # session id is ``process.session_id``.
        # Once the fork has already materialised on disk, the new session
        # is no longer "new" — re-issuing ``--fork-session --session-id <existing>``
        # errors with "Session ID is already in use". Drop the fork source
        # so this turn plain-resumes the materialised session instead.
        fork_source = cli_cfg.get("fork_session_id")
        if fork_source and self.transcript_path(process) is not None:
            fork_source = None
        # Mirror PTY path's FLOWPAD_EXECUTION_SCOPE injection
        # (agentic_process.py:786-788) so headless workers can route
        # CLI calls (e.g. ``flow record``) back to this process.
        env_vars = apply_worker_env(dict(cli_cfg.get("env_vars") or {}), process)
        if getattr(process, "deployment_id", None) or get_assigned_compute_node() is not None:
            # A deployment's agent, and any chat on a hub sandbox, works unattended: it hands a
            # long job to a background subagent or Monitor and ends its turn. ``-p`` kills
            # background tasks 10 minutes after the answer, so the job died mid-run (a QA cycle on
            # a hub box, 2026-10-15). These turns wait for them instead (the keep-alive counts the
            # wait); a process that set its own ceiling keeps it. A desktop chat keeps the default.
            env_vars.setdefault(BACKGROUND_WAIT_ENV, "0")
        try:
            await apply_worker_secret_env(env_vars, process)
            setup_error = None
        except WorkerSpawnError as e:
            setup_error = e  # fails inside the turn: FAILED + start_failure, not a raise from here

        context = AgenticContext.from_cli_config(
            cli_cfg,
            workdir=process.workdir,
            env_vars=env_vars,
            disallowed_tools=cli_cfg.get("disallowed_tools") or [],
            allowed_tools=cli_cfg.get("allowed_tools") or [],
            ignore_user_instructions=bool(cli_cfg.get("ignore_user_instructions")),
            resume_session_id=(fork_source or process.session_id) if (is_resume or fork_source) else None,
            session_id=process.session_id if fork_source else (None if is_resume else process.session_id),
            fork_session=bool(fork_source),
            add_dirs=process.resolved_add_dirs,
            **process._process_asset_context_kwargs(process_assets),
        )

        from flow_sdk.builtin.agentic_process.cli_drivers import api_auth  # noqa: PLC0415

        await api_auth.stamp_api_model(context, process)

        # Lifecycle: flip to RUNNING before launching the worker.
        from flow_sdk.builtin.agentic_process.session_status import StatusEvent

        if process.apply_status(StatusEvent.TURN_STARTED):
            try:
                await process.save()
            except Exception:
                # WARNING so headless / migration callers can observe that
                # lifecycle state isn't being persisted. See the matching
                # change at agentic_process.py:_run_turn.
                logger.warning(
                    "ClaudeDriver.headless_prompt: lifecycle save failed",
                    exc_info=True,
                )

        worker = ClaudeCLIStreamWorker()
        worker.launch_options = process.turn_launch_options(context.permission_mode, context.developer_instructions)
        composed = self.compose_prompt(instruction, process.get_agents_json())

        async def _strip_materialised_fork() -> None:
            """Drop ``fork_session_id`` once the fork's JSONL exists on disk.

            Subsequent launches then plain ``--resume`` the new session instead
            of re-forking from the parent, which errors with "Session ID is
            already in use" against the now-existing new session. Guarded by
            transcript existence so an early-failed fork keeps the parent
            reference for retry.
            """
            if self.transcript_path(process) is None:
                return
            cli_cfg_next = dict(process.cli_config or {})
            if cli_cfg_next.pop("fork_session_id", None) is not None:
                process.cli_config = cli_cfg_next
                try:
                    await process.save()
                except Exception:
                    logger.debug("ClaudeDriver.headless_prompt: fork-strip save failed", exc_info=True)

        async def _after_turn() -> None:
            await _strip_materialised_fork()
            if not process.resolved_model_slug:
                # The CLI can outlive its turn, so the row may have changed since ``process`` was read.
                stored = await type(process).get_by_id(process.id) or process
                await _fill_resolved_model_slug(stored, self.transcript_path(process))
                process.resolved_model_slug = stored.resolved_model_slug

        # The three non-default arguments are claude's documented divergences;
        # each is explained once, on run_headless_turn's own docstring.
        return await run_headless_turn(
            self,
            process,
            worker,
            prompt=composed,
            context=context,
            logger=logger,
            save_running_status=False,
            emit_failure_level=logging.ERROR,
            on_turn_finally=_after_turn,
            setup_error=setup_error,
        )

    def stream_worker(self, process: "AgenticProcess") -> ClaudeCLIStreamWorker:
        return ClaudeCLIStreamWorker()

    async def report_event(
        self,
        process: "AgenticProcess",
        name,
        data: dict,
    ) -> dict:
        return {
            "handled": False,
            "worker": self.name,
            "event_name": getattr(name, "value", str(name)),
            "session_id": process.session_id,
            "reason": "unsupported_event",
        }

    # ── Auth ─────────────────────────────────────────────────────────────────

    async def auth_probe(self) -> WorkerAuthResult:
        """`claude auth status` against the discovered CLI (JSON `loggedIn`)."""
        return await run_worker_auth_probe(self.name)

    # Auth-code + PKCE: the browser shows a code the user pastes BACK into the
    # CLI (no device-flow user_code in the terminal output).
    device_login_spec = DeviceLoginSpec(
        login_argv=("claude", "auth", "login"),
        url_re=re.compile(r"(https://(?:\S*\.)?(?:claude\.(?:ai|com)|anthropic\.com)/\S*oauth\S+)"),
        code_re=None,
        accepts_code_paste=True,
    )

    # ── Transcript discovery ─────────────────────────────────────────────────

    @property
    def session_store_env(self) -> dict[str, str]:
        """Claude's split default config/keychain layout is handled by apply_worker_env."""
        return {}

    @property
    def naming_adapter(self):
        from flow_sdk.builtin.agentic_process.naming.providers import ClaudeNamingAdapter

        return ClaudeNamingAdapter()

    def transcript_descriptor(self, process: "AgenticProcess") -> TranscriptDescriptor | None:
        """Path to the Claude session JSONL — None when no session_id yet."""
        if not process.session_id:
            return None
        from flow_sdk.builtin.agentic_process import transcript_cache  # noqa: PLC0415
        from flow_sdk.fs_store.indexer.functions.claude_sessions import find_claude_session_path

        path = find_claude_session_path(process.session_id, process.workdir, search=transcript_cache.may_search())
        if path is None:
            return None
        return TranscriptDescriptor(
            path=path,
            format=TranscriptFormat.CLAUDE_JSONL,
            source=TranscriptSource.WORKER_SESSION,
            session_id=process.session_id,
        )

    def transcript_path(self, process: "AgenticProcess") -> Path | None:
        descriptor = self.transcript_descriptor(process)
        return descriptor.path if descriptor else None

    def live_session_id(self, pid: int) -> str | None:
        """The session the running worker ``pid`` reports now, from ``<claude home>/sessions/<pid>.json``.

        Claude can move a worker to a new session id by itself (a resume under another account, a
        typed ``/branch``); this file is where it says so. The left arrow on an empty prompt moves the
        conversation to a background session: the file keeps the old id and names that job
        (``parkedJobId``), whose ``jobs/<job>/state.json`` has the new one, reported once it can be
        resumed. None when the file is missing, unreadable or older than the process (a reused pid).
        """
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        home = get_instance_settings().claude_home
        _, reported = _running_worker(home / "sessions" / f"{pid}.json")
        if job := reported.get("parkedJobId"):
            moved = read_json(home / "jobs" / str(job) / "state.json")
            if not moved or _holds_conversation(str(moved.get("sessionId"))):
                reported = moved
        session_id = reported.get("sessionId")
        return session_id if isinstance(session_id, str) and is_valid_entity_id(session_id) else None

    def continued_session_id(self, process: "AgenticProcess") -> str | None:
        """The session that holds the conversation when Claude moved it off the process's own (left arrow)
        and no worker was followed there: the old transcript ends with where it went. None when it did not move."""
        session_id, seen = process.session_id, {process.session_id}
        while (moved := _continued_in(session_id)) and moved not in seen and _holds_conversation(moved):
            seen.add(moved)
            session_id = moved
        return session_id if session_id != process.session_id else None

    def background_workers(self, process: "AgenticProcess") -> list[psutil.Process]:
        """The background workers (left arrow) that run the session of ``process``.

        Claude refuses to resume a session while one runs it. No argv names the session and its
        environment is the supervisor's: its job says which session it runs, the one it left, and in
        its launch flags whose it is (``ClaudeAgentOptions._emit_flags``).
        """
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        settings, found = get_instance_settings(), []
        for path in (settings.claude_home / "sessions").glob("*.json"):
            worker, reported = _running_worker(path)
            if reported.get("kind") != "bg":
                continue
            job = read_json(settings.claude_home / "jobs" / str(reported.get("jobId")) / "state.json")
            env = _settings_env(job.get("respawnFlags") or [])
            ours = (env.get(MARKER_ENV), env.get(ENV_FLOW_INSTANCE)) == (process.id, settings.instance_name)
            if ours and process.session_id in (job.get("sessionId"), job.get("movedFromSessionId")):
                found.append(worker)
        return found

    def transcript_is_final(self, process: "AgenticProcess", path: Path) -> bool:
        """``<session_id>.jsonl`` is the session's only record; a live turn only appends to it."""
        return bool(process.session_id) and path.name == f"{process.session_id}.jsonl"

    async def available_assets(self, process: "AgenticProcess"):
        from flow_sdk.builtin.agentic_process.asset_availability import inventory_inputs
        from flow_sdk.builtin.agentic_process.cli_drivers.claude.asset_inventory import available_assets

        return await available_assets(inventory_inputs(process))

    def asset_search_roots(self, process: "AgenticProcess"):
        from flow_sdk.assets.asset_discovery import AssetSearchRoot, project_ancestors
        from flow_sdk.instance_settings import get_instance_settings
        from flow_sdk.schema.types import EntityType

        settings = get_instance_settings()
        roots = [
            AssetSearchRoot(asset_type=EntityType.SKILL, path=settings.claude_home / "skills", recursive=True),
            AssetSearchRoot(asset_type=EntityType.SUBAGENT, path=settings.claude_home / "agents", recursive=True),
        ]
        for directory in project_ancestors(process.workdir):
            roots.extend(
                [
                    AssetSearchRoot(asset_type=EntityType.SKILL, path=directory / ".claude/skills", recursive=True),
                    AssetSearchRoot(asset_type=EntityType.SUBAGENT, path=directory / ".claude/agents", recursive=True),
                ]
            )
        # --add-dir discovers skills, but does not register custom subagents.
        roots.extend(
            AssetSearchRoot(asset_type=EntityType.SKILL, path=Path(directory) / ".claude/skills", recursive=True)
            for directory in process.resolved_add_dirs
        )
        return roots

    def link_mounted_skills(self, assets_dir: Path, add_dirs: Sequence[str], own: Sequence[str] = ()) -> bool:
        from flow_sdk.assets.process_projection import link_mounted_skills

        return link_mounted_skills(assets_dir, add_dirs, native_mount=".claude/skills", own=own)

    def skills_root(self, process: "AgenticProcess", assets_dir: Path) -> Path:
        """Claude discovers skills from ``.claude/skills`` under the mounted
        assets dir (passed via ``--add-dir``)."""
        return assets_dir / ".claude" / "skills"

    def tail_status(self, transcript_path: Path) -> WorkerStatus:
        """Map the tail of the Claude JSONL to a WorkerStatus."""
        return _tail_status(transcript_path)

    def status_detail(self, transcript_path: Path):
        """Claude Code's own sentence for the turn that failed."""
        from flow_sdk.transcript_analyzer.worker_status import tail_status_detail  # noqa: PLC0415

        return tail_status_detail(transcript_path)

    def goal_met(self, transcript_path: Path) -> bool:
        """The session's ``/goal`` was judged met (newest goal check in the JSONL)."""
        return goal_met(transcript_path)

    def work_in_progress(self, transcript_path: Path, tasks: list[dict]) -> list[dict]:
        """*tasks* less those a ``Stop`` hook lists as running that are not the session's work in progress:
        the person's own ``!`` commands (``person_tasks``) and idle teammates (``teammates``)."""
        types = {t["type"] for t in tasks}
        by_person = person_task_ids(transcript_path) if "shell" in types else ()
        idle = idle_teammates(transcript_path) if "teammate" in types else ()
        return [
            t for t in tasks if t["id"] not in by_person and not (t["type"] == "teammate" and t["description"] in idle)
        ]

    def has_resumable_session(self, process: "AgenticProcess") -> bool:
        from flow_sdk.fs_store.indexer.functions.claude_sessions import get_claude_session

        return bool(process.session_id) and get_claude_session(process.session_id) is not None

    def supports_plan_mode(self, process: "AgenticProcess") -> bool:
        """Claude supports CLI plan mode (``--permission-mode plan`` + the
        ``ExitPlanMode``/``AskUserQuestion`` tools) in headless turns."""
        return True

    # ── History materialisation ──────────────────────────────────────────────

    def load_history(self, process: "AgenticProcess") -> list["FlowData"]:
        if not process.session_id:
            return []
        # A fork has no JSONL of its own until its first turn materialises it
        # (claude copies the parent's history in then). Until that happens, the
        # parent's transcript IS the fork's history — show it right away.
        fork_source = (process.cli_config or {}).get("fork_session_id")
        if fork_source and self.transcript_path(process) is None:
            return _claude_load_session_history(fork_source)
        return _claude_load_session_history(process.session_id)

    # ── Prompt composition ───────────────────────────────────────────────────

    def compose_prompt(
        self,
        instruction: str,
        agents_json: dict | None,
    ) -> str:
        return instruction

    # ── External-session probe ───────────────────────────────────────────────

    def external_session_dirs(self) -> set[str]:
        """Snapshot of ``~/.claude/projects/`` entries that encode an
        agentic-process records path. Tests assert this set doesn't grow.
        """
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        claude_projects = get_instance_settings().claude_projects_dir
        if not claude_projects.is_dir():
            return set()
        return {d.name for d in claude_projects.iterdir() if d.is_dir() and "flow-records-agentic" in d.name}


#: The class ``get_driver`` instantiates for this vendor (looked up by ``VENDORS[...].package``).
DRIVER = ClaudeDriver
