"""OpenAI Codex WorkerDriver — vendor glue for the AgenticProcess driver layer.

Concentrates everything previously expressed as ``if worker_type == CODEX`` in
``AgenticProcess`` so the entity stays vendor-pure: cli_options building,
headless ``codex exec --json`` turn execution, transcript location (process-
local file the worker tee'd), tail-status mapping, history loading, and the
prompt-composition compatibility hook.
"""

from __future__ import annotations

import logging
import re
import tomllib
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.assets.directory import AssetDir
from flow_sdk.builtin.agent_hook import HookEventType
from flow_sdk.builtin.agentic_process.cli_drivers.cli_serialization import (
    render_shell_command,
)
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    AgenticContext,
    AgenticProcessContextKey,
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
from flow_sdk.builtin.agentic_process.cli_drivers.codex import launch_screen
from flow_sdk.builtin.agentic_process.cli_drivers.codex.cli import CodexAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.codex.session_history import (
    codex_transcript_path_for_process,
    find_codex_resumable_session,
    find_codex_session_jsonl,
    find_latest_codex_session_jsonl,
    is_subagent_rollout,
    read_codex_rollout_meta,
)
from flow_sdk.builtin.agentic_process.cli_drivers.codex.session_history import (
    load_session_history as _codex_load_session_history,
)
from flow_sdk.builtin.agentic_process.cli_drivers.codex.session_history import (
    load_transcript_history as _codex_load_transcript_history,
)
from flow_sdk.builtin.agentic_process.cli_drivers.codex.status import (
    codex_tail,
    codex_tail_status,
)
from flow_sdk.builtin.agentic_process.cli_drivers.codex.stream_worker import (
    CodexCLIStreamWorker,
)
from flow_sdk.builtin.agentic_process.cli_drivers.current_model import latest_model, observe_model
from flow_sdk.builtin.agentic_process.cli_drivers.headless_turn import run_headless_turn
from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import (
    to_codex_overrides,
)
from flow_sdk.builtin.agentic_process.process_hooks import (
    SUPPORTED_PROCESS_HOOK_EVENTS,
    build_canonical_hook_data,
    build_process_hook_snapshot,
    normalize_process_hook_events,
)
from flow_sdk.builtin.flowpad_runner_wrapper import get_installed_flow_invocation
from flow_sdk.builtin.hooks.capabilities import process_capability, unsupported
from flow_sdk.builtin.hooks.types import HookCapabilities, HookScope
from flow_sdk.core.flow.models.webhook_flow_data import AgentHookData
from flow_sdk.flowpad_types.vendors import vendor_for
from flow_sdk.responses.response import ApiFailResponse
from flow_sdk.transcript_analyzer import (
    TranscriptDescriptor,
    TranscriptFormat,
    TranscriptSource,
)
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus

VENDOR = vendor_for("codex")

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
    from flow_sdk.responses.response import ApiResponse
    from flow_sdk.schema.data_spec.mcp_spec import McpSpec

logger = logging.getLogger(__name__)

# Codex surfaces turn/permission/model context the other vendors do not.
_CANONICAL_FIELDS = (
    "hook_event_name",
    "prompt",
    "session_id",
    "cwd",
    "transcript_path",
    "turn_id",
    "permission_mode",
    "model",
    "source",
    "reason",
)


#: Codex reads ``hooks.<Event>`` from config.toml (User/Project — added by the
#: config writer) and accepts the same table as ``-c`` launch overrides
#: (Process). Only the launch route is wired today.
#: Verified against codex-cli 0.147.0: ``hooks.<Event>`` IS a real config.toml
#: key and a ``[hooks]`` table parses clean, but a file-declared hook is
#: SILENTLY SKIPPED unless its trust is persisted — measured directly: the same
#: hook fires with ``--dangerously-bypass-hook-trust`` and does nothing without
#: it. Only the interactive TUI writes that trust record (``hooks.state``), and
#: forging one on the user's behalf would defeat a deliberate vendor safety
#: gate. A hook we launch carries the bypass flag; a run we did NOT launch
#: cannot — which is exactly what global scope has to serve. So global stays
#: unsupported until trust can be granted honestly.
_TRUST_GATE = (
    "codex silently skips a config.toml hook whose trust is not persisted, and only "
    "its interactive TUI can grant that trust"
)

_HOOK_CAPABILITIES: "HookCapabilities" = {
    HookScope.USER: unsupported(_TRUST_GATE),
    HookScope.PROJECT: unsupported(_TRUST_GATE),
    HookScope.PROCESS: process_capability(),
}


def _turn_model(event: dict) -> str | None:
    payload = event.get("payload")
    if event.get("type") == "turn_context" and isinstance(payload, dict):
        return payload.get("model")
    return None


def _settings_layers(process: "AgenticProcess") -> list[tuple[Path, dict]]:
    """Codex's settings for this session, each with its folder: trusted project layers nearest first, then the
    user's profile, then the user's own."""
    from flow_sdk.assets.asset_discovery import project_ancestors
    from flow_sdk.instance_settings import get_instance_settings

    path = get_instance_settings().codex_config_path
    config = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    layers: list[tuple[Path, dict]] = []
    if process.workdir:
        directories = project_ancestors(process.workdir)
        projects = config.get("projects", {})
        trust = projects.get(str(directories[0]), projects.get(str(directories[-1]), {})).get("trust_level")
        # The PTY builder supplies explicit project trust only under full access.
        mode = (process.cli_config or {}).get("permission_mode", "bypassPermissions")
        if trust == "trusted" or (process.pty_mode and mode == "bypassPermissions"):
            for directory in directories:
                local = directory / ".codex" / "config.toml"
                if local.is_file():
                    layers.append((local.parent, tomllib.loads(local.read_text(encoding="utf-8"))))
    profile = config.get("profiles", {}).get(config.get("profile"), {})
    return [*layers, (path.parent, profile), (path.parent, config)]


def _configured_model(process: "AgenticProcess") -> str | None:
    return next((model for _, layer in _settings_layers(process) if (model := layer.get("model"))), None)


def _user_writable_roots(process: "AgenticProcess") -> list[str] | None:
    """The folders the user's settings let Codex write to; None when a permission profile decides instead."""
    try:
        layers = _settings_layers(process)
    except (OSError, tomllib.TOMLDecodeError):
        return []  # Codex reports its own broken settings when it starts
    if any(layer.get("default_permissions") for _, layer in layers):
        return None
    for folder, layer in layers:
        if (roots := layer.get("sandbox_workspace_write", {}).get("writable_roots")) is not None:
            return [str(folder / Path(root).expanduser()) for root in roots]
    return []


class CodexDriver:
    """Vendor glue for OpenAI Codex. Implements the ``WorkerDriver`` Protocol."""

    def prepare_instruction_assets(self, assets: "AssetDir", instructions: str) -> "Path | None":
        from flow_sdk.assets.instruction_projection import project_instructions

        return project_instructions(assets, instructions, discovery_file='AGENTS.md')

    name = VENDOR.key
    supports_process_hooks = True
    process_hooks_use_assets = False
    # Codex's TUI needs a discrete Enter after the paste settles, not a
    # trailing \r in the pasted text (Shell.paste_then_submit).
    pty_submits_on_paste = False
    launch_screen = launch_screen  # its question to trust the folder, and the card's fix
    pty_composer_ready_pattern = launch_screen.READY
    # What it announces when it asks for permission (OSC 9, turned on by ``_permission_announcement_flags``):
    # ``Approval requested: <command>``, ``Codex wants to edit <files>``. The group is what it asks about.
    pty_permission_pattern = re.compile(
        rb"\x1b\]9;(?:Approval requested: |(?=Approval requested|Codex wants))([^\x07\x1b]+)(?:\x07|\x1b\\)"
    )
    # Its answers have letters beside the numbers: "Yes, proceed (y)", "don't ask again (p)".
    pty_permission_letters = (b"y", b"p", b"a", b"d", b"n")
    # A PTY launch drops the prompt (codex reads it from stdin); prompt() types it.
    pty_launch_drops_prompt = True
    pins_resume_cwd = False  # codex mints its own rollout; no Claude transcript-cwd pinning

    # ── CLI shape ────────────────────────────────────────────────────────────

    @staticmethod
    def pty_turn_complete(entry: "Any", *, active_turn_id: str | None) -> bool:
        """Codex records ``event_msg.task_complete``, sometimes with a turn id.

        A present ``turn_id`` must correlate EXACTLY with the turn we saw start
        — a mismatch belongs to another turn and must not end this one. Codex
        often omits it, and a bare ``task_complete`` does refer to the active
        turn, so treat absence as a match rather than waiting out the
        inactivity fallback.
        """
        if getattr(entry, "subtype", "") != "event_msg.task_complete":
            return False
        payload = getattr(entry, "payload", None)
        completed_turn_id = ""
        if isinstance(payload, dict):
            completed_turn_id = str(payload.get("turn_id") or "")
        if not completed_turn_id:
            return True
        return completed_turn_id == active_turn_id

    async def get_current_model(self, process: "AgenticProcess") -> str | None:
        def session():
            # Discovery for launch can fall back to another rollout for the cwd.
            # A display read must only consult this exact thread.
            path = find_codex_resumable_session(process.session_id)
            return latest_model(path, _turn_model, process=process)

        return await observe_model(process, session, lambda: _configured_model(process))

    def cli_options(self, process: "AgenticProcess") -> CodexAgentOptions:
        """Build a Codex CLI command for ``process``.

        Codex doesn't accept inline ``--agents`` like Claude. We surface the
        embedded sub-agent names as ``skill_names`` so ``cmd_line`` reflects them
        (some tests assert on this); the instruction bodies are delivered via
        generated process instruction assets.
        """
        cmd = CodexAgentOptions.from_json(process.cli_config)
        stamped_rollout = find_codex_session_jsonl(process.session_id) if process.session_id else None
        if stamped_rollout is not None and is_subagent_rollout(stamped_rollout):
            # A sub-agent thread adopted by an older build. Codex will not resume
            # it, so forget it: this launch starts fresh and its own rollout is
            # adopted in its place.
            logger.warning(
                "CodexDriver: process %s session %s is a sub-agent thread, not a session; starting fresh",
                process.id, process.session_id,
            )
            process.session_id = None
        cmd.session_id = process.session_id
        if process.session_id:
            cmd.fork_session_id = None  # Once adopted, reopen the child instead of forking again.
        cmd.workdir = process.workdir
        cmd.add_dirs = process.resolved_add_dirs
        agents_json = process.get_agents_json()
        if agents_json:
            cmd.skill_names = list(agents_json.keys())
        # ``pty_mode=True`` means an interactive PTY transport — codex's
        # interactive TUI is the bare ``codex`` invocation, NOT ``codex exec
        # --json``. Toggle ``json_stream`` so ``to_spawn_args`` emits the right
        # argv. Headless print-mode turns flip back through ``CodexCLIStreamWorker``
        # which always uses the json-stream shape. (Keys on the transport intent,
        # not ``visible`` — tab visibility never changes the worker argv.)
        if process.pty_mode:
            cmd.json_stream = False
            cmd.ephemeral = False
            if cmd.permission_mode != "bypassPermissions":
                cmd.user_writable_roots = partial(_user_writable_roots, process)
        return cmd

    def restart_snapshot(
        self,
        process: "AgenticProcess",
        options: AgentOptions,
    ) -> dict:
        return restart_payload_from_cli_options(options)

    def process_hook_snapshot(self, events: Sequence[HookEventType]) -> dict[str, Any]:
        return build_process_hook_snapshot(events, provider=self.name)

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
        normalized = normalize_process_hook_events(events, provider=self.name)
        if not normalized:
            return ProcessHookRuntime()
        if not is_valid_entity_id(process_id):
            raise ValueError(f"Invalid agentic process id: {process_id!r}")

        command, prefix_args = get_installed_flow_invocation()
        flow_argv = [
            command,
            *prefix_args,
            "hooks",
            "report",
            "--process-id",
            process_id,
        ]
        handler = {
            "type": "command",
            "command": render_shell_command(flow_argv, "linux"),
            "commandWindows": render_shell_command(flow_argv, "win32"),
        }
        # Codex names its events exactly as we do, and ``hooks`` is a TOML
        # table with one key per event.
        return ProcessHookRuntime(
            config_overrides=(
                ("features.hooks", True),
                *(
                    (
                        f"hooks.{event.value}",
                        [{"hooks": [handler]}],
                    )
                    for event in normalized
                ),
            ),
            bypass_hook_trust=True,
        )

    # ── Per-process MCP ──────────────────────────────────────────────────
    supports_process_mcp = True

    def prepare_process_mcp(self, specs: "Sequence[McpSpec]") -> ProcessMcpRuntime:
        """``-c mcp_servers.<name>.<key>=<toml>`` — fileless, like the hooks.

        Per-leaf keys rather than one whole-table override so a process's
        servers MERGE with ``$CODEX_HOME/config.toml`` instead of replacing it.
        ``to_codex_overrides`` raises before any launch on a name codex cannot
        address (its ``-c`` parser splits keys on dots).
        """
        if not specs:
            return ProcessMcpRuntime()
        return ProcessMcpRuntime(config_overrides=to_codex_overrides(specs))

    def normalize_process_hook_data(
        self,
        process_id: str,
        raw_hook_data: dict[str, Any],
    ) -> AgentHookData:
        event = raw_hook_data.get("hook_event_name")
        if event not in SUPPORTED_PROCESS_HOOK_EVENTS:
            raise ValueError(f"Unsupported Codex process hook event: {event!r}")
        return build_canonical_hook_data(process_id, raw_hook_data, fields=_CANONICAL_FIELDS)

    # ── Per-turn execution ───────────────────────────────────────────────────

    async def headless_prompt(
        self,
        process: "AgenticProcess",
        instruction: str,
    ) -> "ApiResponse":
        """Headless ``codex exec --json`` execution.

        No Shell entity, no PTY: codex events stream from a child process
        whose stdout is tee'd into ``<process_record_dir>/codex_transcript.jsonl``.
        ``stream_transcript()`` and ``tail_status()`` operate on that file.
        """
        try:
            await process.get_project()
        except Exception:
            logger.debug("CodexDriver.headless_prompt: get_project failed", exc_info=True)
        process_assets = await process.prepare_process_assets()
        if not process.workdir:
            return ApiFailResponse(message="codex prompt: workdir is not set")

        full_prompt = self.compose_prompt(instruction, process.get_agents_json())

        cli_cfg = process.cli_config or {}
        env_vars = apply_worker_env(dict(cli_cfg.get("env_vars") or {}), process)
        try:
            await apply_worker_secret_env(env_vars, process)
            setup_error = None
        except WorkerSpawnError as e:
            setup_error = e  # fails inside the turn: FAILED + start_failure, not a raise from here
        context = AgenticContext.from_cli_config(
            cli_cfg,
            workdir=process.workdir,
            env_vars=env_vars,
            # Resume ONLY when codex actually has a rollout for this id. Codex
            # (unlike claude) mints its own rollout id — a preassigned/PTY
            # ``session_id`` that codex never wrote (e.g. a fresh chat tab, or a
            # PTY session killed before its first turn) has no rollout, and
            # ``codex exec resume <unknown-id>`` exits with an error. Starting
            # fresh lets the worker mint a rollout; its real id is captured from
            # the stream below and persisted back onto ``process.session_id``.
            resume_session_id=process.session_id if self.has_resumable_session(process) else None,
            add_dirs=list(process.resolved_add_dirs or []),
            **process._process_asset_context_kwargs(process_assets),
        )

        from flow_sdk.builtin.agentic_process.cli_drivers import api_auth  # noqa: PLC0415

        await api_auth.stamp_api_model(context, process)

        worker = CodexCLIStreamWorker.for_process(process.id)
        return await run_headless_turn(
            self, process, worker, prompt=full_prompt, context=context, logger=logger,
            setup_error=setup_error,
        )

    def stream_worker(self, process: "AgenticProcess") -> CodexCLIStreamWorker:
        return CodexCLIStreamWorker.for_process(process.id)

    # ── Auth ─────────────────────────────────────────────────────────────────

    async def auth_probe(self) -> WorkerAuthResult:
        """`codex login status` against the discovered CLI (exit-code based)."""
        return await run_worker_auth_probe(self.name)

    # RFC-8628 device flow. Requires "Allow device code login" enabled on the
    # user's ChatGPT account; the CLI errors clearly when it isn't.
    device_login_spec = DeviceLoginSpec(
        login_argv=("codex", "login", "--device-auth"),
        url_re=re.compile(r"(https://auth\.openai\.com/\S+)"),
        code_re=re.compile(r"^\s*([A-Z0-9]{2,10}-[A-Z0-9]{2,10})\s*$", re.MULTILINE),
        accepts_code_paste=False,
    )

    # ── Transcript discovery ─────────────────────────────────────────────────

    @property
    def session_store_env(self) -> dict[str, str]:
        """Keep the worker's native store aligned with backend discovery."""
        from flow_sdk.instance_settings import get_instance_settings

        return {"CODEX_HOME": str(get_instance_settings().codex_home)}

    @property
    def naming_adapter(self):
        from flow_sdk.builtin.agentic_process.naming.providers import CodexNamingAdapter

        return CodexNamingAdapter()

    def transcript_descriptor(self, process: "AgenticProcess") -> TranscriptDescriptor | None:
        """Resolve the Codex transcript for READING (history / prompts / status).

        Transcript↔output alignment: the rollout (``~/.codex/sessions/...``) is the
        canonical, complete record — user-message entries AND assistant output, all
        turns, one resumed session. The process-local file is only the tee'd
        ``codex exec --json`` *stdout* — assistant output with NO user-message entry
        (the headless prompt is an argv, not a stream event), so ``transcript/prompts``
        came back empty for headless. Prefer the rollout for BOTH transports (visible
        already did); fall back to the stdout tee only before codex mints/captures
        its rollout id. (Live streaming reads the worker stdout directly, not this.)
        """
        rollout = self._rollout_descriptor(process)
        if rollout is not None:
            return rollout
        return self._process_local_descriptor(process)

    def transcript_path(self, process: "AgenticProcess") -> Path | None:
        descriptor = self.transcript_descriptor(process)
        return descriptor.path if descriptor else None

    def transcript_is_final(self, process: "AgenticProcess", path: Path) -> bool:
        """Only the rollout named for this session id is final: the stdout tee is
        superseded once it appears, and a cwd/launch-time match is a guess."""
        return bool(process.session_id) and path.name.endswith(f"-{process.session_id}.jsonl")

    async def available_assets(self, process: "AgenticProcess"):
        from flow_sdk.builtin.agentic_process.asset_availability import inventory_inputs
        from flow_sdk.builtin.agentic_process.cli_drivers.codex.asset_inventory import available_assets

        return await available_assets(inventory_inputs(process))

    def asset_search_roots(self, process: "AgenticProcess"):
        from flow_sdk.assets.asset_discovery import AssetSearchRoot, project_ancestors
        from flow_sdk.instance_settings import get_instance_settings
        from flow_sdk.schema.types import EntityType

        settings = get_instance_settings()
        roots = [
            AssetSearchRoot(asset_type=EntityType.SKILL, path=settings.codex_home / "skills", recursive=True),
            AssetSearchRoot(asset_type=EntityType.SKILL, path=settings.user_home / ".agents/skills", recursive=True),
            AssetSearchRoot(asset_type=EntityType.SKILL, path=Path("/etc/codex/skills"), recursive=True),
        ]
        roots.extend(AssetSearchRoot(asset_type=EntityType.SKILL, path=directory / ".agents/skills", recursive=True)
                     for directory in project_ancestors(process.workdir))
        # --add-dir grants workspace access; it does not register skill roots
        # or turn Claude markdown subagents into Codex agents.
        return roots

    def skills_root(self, process: "AgenticProcess", assets_dir: Path) -> Path:
        """Codex discovers skills only from ``$CODEX_HOME/skills`` (a global,
        non-per-process location), not from a mounted ``--add-dir``."""
        from flow_sdk.instance_settings import get_instance_settings

        return get_instance_settings().codex_home / "skills"

    def _process_local_descriptor(self, process: "AgenticProcess") -> TranscriptDescriptor | None:
        """Process-local JSONL the headless codex worker tee'd."""
        path = codex_transcript_path_for_process(process.id)
        if not path.exists():
            return None
        return TranscriptDescriptor(
            path=path,
            format=TranscriptFormat.CODEX_STREAM,
            source=TranscriptSource.PROCESS_LOCAL,
            session_id=process.session_id or "",
        )

    def _rollout_descriptor(self, process: "AgenticProcess") -> TranscriptDescriptor | None:
        path: Path | None = None
        if process.session_id:
            path = find_codex_resumable_session(process.session_id)
        if path is None:
            # BOUNDED, like copilot and opencode: the newest rollout for a cwd is
            # another process's unless it is newer than this one — adopting it
            # streamed that turn's ``turn.completed`` and ended before this prompt
            # was typed. This worker's launch is the bound when Flowpad launched it;
            # a session the user typed into a terminal has no launch, so its own
            # process start is the bound. Unbounded is what must not happen.
            started_at = self._worker_started_at(process) or self._process_started_at(process)
            if started_at is None:
                return None
            path = find_latest_codex_session_jsonl(cwd=process.workdir, started_at=started_at)
        if path is None or not path.exists():
            return None
        meta = read_codex_rollout_meta(path)
        session_id = str(meta.get("id") or process.session_id or "")
        return TranscriptDescriptor(
            path=path,
            format=TranscriptFormat.CODEX_ROLLOUT,
            source=TranscriptSource.WORKER_SESSION,
            session_id=session_id,
        )

    def _worker_started_at(self, process: "AgenticProcess") -> str | None:
        context = process.context_data or {}
        value = context.get(AgenticProcessContextKey.WORKER_STARTED_AT.value)
        return str(value) if value else None

    def _process_started_at(self, process: "AgenticProcess") -> str | None:
        """When this process itself began — the bound for a session nobody launched."""
        created = getattr(process, "created_date", None)
        if created is None:
            return None
        return created.isoformat() if hasattr(created, "isoformat") else str(created)

    def tail_status(self, transcript_path: Path) -> WorkerStatus:
        return codex_tail_status(transcript_path)

    def pending_user_kind(self, transcript_path: Path) -> str | None:
        """What the worker waits on the person for: ``"question"`` or ``"plan"``."""
        return codex_tail(transcript_path).asked

    def status_detail(self, transcript_path: Path):
        """Codex's own sentence for the turn that failed."""
        return codex_tail(transcript_path).error

    def has_resumable_session(self, process: "AgenticProcess") -> bool:
        return bool(process.session_id) and find_codex_resumable_session(process.session_id) is not None


    def supports_plan_mode(self, process: "AgenticProcess") -> bool:
        # Codex has no CLI plan-mode equivalent yet; tracked as a follow-up.
        return False

    # ── History materialisation ──────────────────────────────────────────────

    def load_history(self, process: "AgenticProcess") -> list["FlowData"]:
        descriptor = self.transcript_descriptor(process)
        if descriptor is not None:
            return _codex_load_transcript_history(descriptor.path)
        return _codex_load_session_history(process.session_id or "", process_id=process.id)

    # ── Prompt composition ───────────────────────────────────────────────────

    def compose_prompt(
        self,
        instruction: str,
        agents_json: dict | None,
    ) -> str:
        return instruction

    # ── External-session probe ───────────────────────────────────────────────

    def external_session_dirs(self) -> set[str]:
        """Snapshot of ``~/.codex/sessions/`` rollout file names.

        ``--ephemeral`` should keep this set empty between turns, mirroring
        the Claude driver's ``flow-records-agentic`` invariant.
        """
        from flow_sdk.instance_settings import get_instance_settings

        sessions_root = get_instance_settings().codex_sessions_dir
        if not sessions_root.is_dir():
            return set()
        return {p.name for p in sessions_root.rglob("rollout-*.jsonl")}


#: The class ``get_driver`` instantiates for this vendor (looked up by ``VENDORS[...].package``).
DRIVER = CodexDriver
