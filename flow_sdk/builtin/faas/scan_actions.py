"""ScanActionsMixin — resource scanning & agentic process actions for ComputeNode."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path

from flow_sdk import toplog
from flow_sdk.builtin.faas import scan_indexer
from flow_sdk.builtin.faas.project_list import (
    _project_id_for_cwd,
    cached_project_cwds,
    invalidate_project_list_cache,
)
from flow_sdk.builtin.faas.project_list import (
    list_projects_from_indexer as _list_projects_from_indexer,
)
from flow_sdk.flowpad_types.vendors import VENDOR_KEYS, vendor_for, vendor_or_none
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


def _bad_worker_type(raw: str) -> str:
    return f"worker_type must be one of {', '.join(repr(k) for k in sorted(VENDOR_KEYS))} (got {raw!r})"


def _resolve_session_record(session_id: str, hint: str | None = None):
    """Locate a session record on disk by id, auto-discovering worker_type.

    With ``hint`` set to a known vendor, ONLY that backend is probed. Without a
    hint, Claude is tried first, then Codex, then Copilot, then OpenCode.

    Each branch is an inclusion test (``hint in (None, "<vendor>")``). They used
    to be exclusion lists naming the *other* vendors, which silently stopped
    skipping as soon as a fourth vendor existed: ``hint="opencode"`` satisfied
    all three of them and probed claude, codex and copilot first — defeating the
    entire purpose of passing a hint.

    Returns ``(record, worker_type)`` on hit; ``(None, None)`` on miss.
    Worker_type is the canonical query/api spelling.
    """
    if hint is not None and hint not in VENDOR_KEYS:
        return None, None

    if hint in (None, "claude"):
        from flow_sdk.fs_store.indexer.functions.claude_sessions import get_claude_session

        rec = get_claude_session(session_id)
        if rec is not None:
            return rec, "claude"

    if hint in (None, "codex"):
        from flow_sdk.fs_store.indexer.functions.codex_sessions import get_codex_session

        rec = get_codex_session(session_id)
        if rec is not None:
            return rec, "codex"

    if hint in (None, "copilot"):
        from types import SimpleNamespace

        from flow_sdk.assets.types.copilot_meta import read_copilot_session_meta
        from flow_sdk.builtin.agentic_process.cli_drivers.copilot.session_history import find_copilot_session_jsonl

        path = find_copilot_session_jsonl(session_id)
        if path is not None:
            meta = read_copilot_session_meta(path)
            return SimpleNamespace(
                cwd=meta.get("cwd"),
                name=session_id,
                jsonl_path=str(path),
                source_file=str(path),
            ), "copilot"

    if hint in (None, "opencode"):
        # OpenCode keeps sessions in SQLite, not in a per-session file, so the
        # "record" is synthesized from the store row plus the projection the
        # driver materialises. Probed LAST: its ids are ``ses_…``-prefixed and
        # cannot collide with the UUID/rollout ids above, so order is only cost.
        from types import SimpleNamespace

        from flow_sdk.builtin.agentic_process.cli_drivers.opencode.session_history import (
            find_opencode_session,
            opencode_session_cwd,
        )

        if find_opencode_session(session_id) is not None:
            return SimpleNamespace(
                cwd=opencode_session_cwd(session_id),
                name=session_id,
                jsonl_path=None,
                source_file=None,
            ), "opencode"

    if hint in (None, "deepagents"):
        # Deep Agents sessions are LangGraph checkpoint DBs FlowPad's own runner writes, one
        # file per session id — a store like opencode's, so the record is synthesized the same
        # way. A checkpoint carries no cwd; the process row that owns the session does.
        from types import SimpleNamespace

        from flow_sdk.builtin.agentic_process.cli_drivers.deepagents.session_history import (
            find_deepagents_session,
        )

        if find_deepagents_session(session_id) is not None:
            return SimpleNamespace(cwd=None, name=session_id, jsonl_path=None, source_file=None), "deepagents"

    return None, None


# ─────────────────────────────────────────────────────────────────────────────
# launch pre-flight — a "needs a human" verdict is a 4xx, not a 500
# ─────────────────────────────────────────────────────────────────────────────


def _start_failure_response(reason, worker_type: str, fallback: ApiFailResponse) -> ApiFailResponse:
    """Classify a spawn failure that got past the pre-flight.

    The pre-flight can still lose a race — a CLI deleted between the check and
    the spawn. ``LaunchError.classify`` already recognises ``WorkerSpawnError``
    and the "no … installation discovered" text, so a config verdict answers
    4xx here instead of inheriting the 500 default (which ``response.py`` would
    otherwise stamp on — the FLOWPAD-1971 symptom). Anything transient keeps the
    caller's original response.
    """
    # Function-local, like every other capability/driver import in this module:
    # a module-level import of either one is a circular import (scan_actions is
    # reached while ComputeNode/AgenticProcess are still partially initialized).
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
        worker_capability_kind,
    )
    from flow_sdk.builtin.agentic_process.launch_health import LaunchError, LaunchHealth, launch_refusal
    from flow_sdk.core.capabilities.registry import get_capability_registry

    exc = reason if isinstance(reason, BaseException) else RuntimeError(str(reason))
    verdict = LaunchError.classify(exc, worker_type)
    if verdict.health is not LaunchHealth.CONFIG_ERROR:
        return fallback
    # The capability spec is the SSOT for what a harness is *called*; the worker
    # type (``claude_code``) is an internal token and reads like one in a toast.
    name = get_capability_registry().get(worker_capability_kind(worker_type)).spec.name
    return launch_refusal(f"{name} is not available on this machine.", verdict.wire(evidence=str(exc)))


def _refuse(code, worker_type: str, message: str, facts=None) -> ApiFailResponse:
    from flow_sdk.builtin.agentic_process.launch_health import LaunchError, code_for_refusal, launch_refusal

    return launch_refusal(message, LaunchError.of(code_for_refusal(code), message, worker_type).wire("preflight", evidence=message, facts=facts))


class ScanActionsMixin:
    async def _scan_scoped_roots(self):
        """Full-coverage (user + all projects) indexer roots for resource scans."""
        from flow_sdk.fs_store.operations.all_projects import join_projects, scope_filter_for

        # The project cwds come from the list-projects disk snapshot (single-flight,
        # cached): a dashboard fires one listing per resource type at once, and a
        # fresh walk per request ran them all in parallel. The entity join stays fresh.
        projects = await join_projects(await cached_project_cwds(), create_missing=False)
        # Background resource scan — gate protected folders rather than prompting.
        return await self._resolve_scoped_roots(scope_filter_for(projects), foreground=False)

    async def _scan_resources(self) -> ApiResponse:
        """Scan specific resource type with optional time window filtering.

        Ported from FlowPad: flowpad/hub/builtin/faas/compute_node.py
        Desktop stub: returns empty results since system_profile scripts
        are not available in desktop mode.

        Query params:
            type: Resource type (hook, mcp_server, session, etc.)
            time_start: ISO timestamp for window start
            time_end: ISO timestamp for window end
            parent_id: Parent resource ID for child resources
            limit: Max items (default 100)
            offset: Pagination offset (default 0)

        Returns:
            ApiResponse with items, scanned_window, total_count, has_more, resource_type
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        resource_type = request_info.get_param("type")
        if not resource_type:
            return ApiFailResponse(message="type parameter is required")

        limit_str = request_info.get_param("limit")
        offset_str = request_info.get_param("offset")
        limit = int(limit_str) if limit_str else 100
        offset = int(offset_str) if offset_str else 0

        time_start = request_info.get_param("time_start")
        time_end = request_info.get_param("time_end")
        parent_id = request_info.get_param("parent_id")
        time_window = None
        if time_start or time_end:
            time_window = {"start": time_start, "end": time_end}

        try:
            scoped_roots = await self._scan_scoped_roots()
            result = await scan_indexer.scan_resources_from_indexer(
                resource_type,
                scoped_roots,
                time_window=time_window,
                parent_id=parent_id,
                limit=limit,
                offset=offset,
            )
            return ApiSuccessResponse(data=result)
        except Exception as e:
            logging.exception(f"scan-resources failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_get_resource_summary(self) -> ApiResponse:
        """Get quick counts per resource type without full scan.

        Ported from FlowPad: flowpad/hub/builtin/faas/compute_node.py
        Desktop stub: returns empty summary.

        Returns:
            ApiResponse with dict mapping resource_type -> count
        """
        try:
            scoped_roots = await self._scan_scoped_roots()
            result = await scan_indexer.get_resource_summary_from_indexer(scoped_roots)
            return ApiSuccessResponse(data=result)
        except Exception as e:
            logging.exception(f"get-resource-summary failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_item(self) -> ApiResponse:
        """Scan a specific item type (costOverview, sessions, projects, etc).

        Ported from FlowPad: flowpad/hub/builtin/faas/compute_node.py
        Desktop stub: returns empty result.

        Query params:
            type: Item type to scan (e.g., costOverview, sessions, projects)
            limit: Max sessions to analyze (default 100)

        Returns:
            ApiResponse with the scanned item data
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        item_type = request_info.get_param("type")
        if not item_type:
            return ApiFailResponse(message="type parameter is required")

        # Cost / context moved to dedicated analytics actions
        # (get-cost-overview / get-claude-context).
        # scan-item now only serves a flat resource-type list (e.g. skills).
        _ITEM_TO_RESOURCE = {
            "skills": "skill",
            "agents": "subagent",
            "commands": "command",
            "hooks": "hook",
            "mcpServers": "mcp_server",
            "plugins": "plugin",
            "sessions": "claude_session",
        }
        resource = _ITEM_TO_RESOURCE.get(item_type)
        if resource is None:
            return ApiSuccessResponse(data=None)

        try:
            scoped_roots = await self._scan_scoped_roots()
            res = await scan_indexer.scan_resources_from_indexer(resource, scoped_roots, limit=0)
            return ApiSuccessResponse(data=res.get("items", []))
        except Exception as e:
            logging.exception(f"scan-item failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_clear_skill_usage(self) -> ApiResponse:
        """Clear all skill usage counters from ~/.claude.json."""
        try:
            from flow_sdk.fs_store.operations.claude_settings import clear_skill_usage

            cleared = clear_skill_usage()
            return ApiSuccessResponse(data={"cleared": cleared})
        except Exception as e:
            logging.exception(f"clear-skill-usage failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_clear_cli_log(self) -> ApiResponse:
        """Clear all CLI invocation log entries."""
        try:
            from flow_sdk.cli.cli_log import clear_log

            count = clear_log()
            return ApiSuccessResponse(data={"cleared": count})
        except Exception as e:
            logging.exception(f"clear-cli-log failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_list_projects(self) -> ApiResponse:
        """List projects from the indexed Claude/Codex project records.

        Returns:
            ApiResponse with projects list and total_count
        """
        try:
            request_info = get_current_request_info()
            # ``?workspace=<id>`` keeps the rows of that workspace; absent → every
            # project, exactly the list before workspaces existed.
            workspace = request_info.get_param("workspace") if request_info else None
            result = await _list_projects_from_indexer(workspace=workspace or None)
            return ApiSuccessResponse(data=result)
        except Exception as e:
            logging.exception(f"list-projects failed: {e}")
            return ApiFailResponse(message=str(e))

    # ── project cleanup ────────────────────────────────────────────────────
    #
    # The picker's scan counts candidates (cheap, shallow); these serve the
    # screen that acts on them. Nothing here runs on its own: the report is
    # read-only, and the mutations act on ids the caller named.

    async def _scan_project_cleanup_report(self) -> ApiResponse:
        """Every project with the detail the cleanup screen shows.

        Reuses the project list rather than re-scanning, so the harness columns
        agree with the picker by construction. Adds a bounded file walk and a
        ``.git`` probe — ~0.36s over 1,250 projects.
        """
        from flow_sdk.fs_store.operations.project_cleanup import assess_all  # noqa: PLC0415

        try:
            listing = await _list_projects_from_indexer()
            specs, _summary = assess_all(listing.get("projects") or [])
            return ApiSuccessResponse(
                data={
                    "projects": [spec.model_dump(mode="json") for spec in specs],
                    "total_count": len(specs),
                }
            )
        except Exception as e:
            logging.exception(f"project-cleanup-report failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_project_git_detail(self) -> ApiResponse:
        """Git remote + dirty state for ONE project, resolved on row expand.

        Split out of the report because each answer costs a subprocess pair;
        resolving them for a whole listing would be a thousand process spawns
        for information the reader looks at one line of.
        """
        from flow_sdk.fs_store.operations.project_cleanup import git_detail  # noqa: PLC0415

        request_info = get_current_request_info()
        cwd = request_info.get_param("cwd") if request_info else None
        if not cwd:
            return ApiFailResponse(message="cwd parameter is required", status_code=400)
        try:
            return ApiSuccessResponse(data=git_detail(cwd).model_dump(mode="json"))
        except Exception as e:
            logging.exception(f"project-git-detail failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_project_cleanup_apply(self, *, permanent: bool) -> ApiResponse:
        """Run one cleanup action over a named set of projects.

        Body: ``{"project_ids": [...]}``. Takes a list so a selection is one
        round trip, and reports **per project** rather than one overall verdict:
        a refused guard on one row must not read as a failure of the other
        forty-nine, and a partial result the caller cannot see is worse than
        either outcome.

        The harness index is built ONCE for the whole call. Each harness store
        answers "do you know this project" only by being read whole, so
        resolving it per project made a fifty-project delete fifty full
        rescans.
        """
        from flow_sdk.builtin.project import Project  # noqa: PLC0415
        from flow_sdk.fs_store.operations.project_cleanup import (  # noqa: PLC0415
            CleanupRefused,
            HarnessIndex,
            guard_deletable,
            on_unavailable_volume,
            remove_from_harness,
            trash_unrecorded_project,
        )

        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")
        try:
            body = await request_info.request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            return ApiFailResponse(message="Body must be a JSON object", status_code=400)
        wanted = body.get("project_ids") or []
        if not isinstance(wanted, list) or not wanted:
            return ApiFailResponse(message="'project_ids' must be a non-empty list", status_code=400)

        # The folder of each row, as the screen sent it. Only a folder the listing found with no
        # Project row behind it needs it — its id is derived from its path, which is checked below.
        sent_cwds = body.get("cwds") if isinstance(body.get("cwds"), dict) else {}
        index = await asyncio.to_thread(HarnessIndex.build)
        results: list[dict] = []
        for project_id in wanted:
            try:
                # The entity carries the cwd, so the mutation does not pay for
                # the 3-5s project listing just to look one up.
                project = await Project.get_by_id(str(project_id))
                if project is None:
                    cwd = str(sent_cwds.get(project_id) or "")
                    if not cwd or _project_id_for_cwd(cwd) != project_id:
                        results.append({"project_id": project_id, "ok": False, "error": "Unknown project"})
                        continue
                    row = {"cwd": cwd, "name": Path(cwd).name}
                    action = trash_unrecorded_project if permanent else remove_from_harness
                    outcome = await asyncio.to_thread(action, row, index)
                    results.append({"project_id": project_id, "ok": True, **outcome})
                    continue
                row = {"cwd": project.fs_storage_mount_path or "", "name": project.name}
                if permanent:
                    # A row whose folder is gone is an orphan: nothing on disk to
                    # guard, wherever the path was, and removing the row IS the
                    # whole job. "keep" makes sure no folder is ever touched. A broken
                    # symlink counts as gone, as `classify` (which stats through it) says.
                    orphan = not row["cwd"] or not os.path.exists(row["cwd"])
                    if orphan and row["cwd"] and on_unavailable_volume(row["cwd"]):
                        # Not gone, just unreachable: removing the row would also drop
                        # its chats while the folder may come back with its drive.
                        raise CleanupRefused(f"{row['cwd']} is on a drive that is not connected")
                    if not orphan:
                        guard_deletable(row["cwd"])
                    # Deleting the ROW is `_delete_with_children`'s job: it also
                    # purges child records and their bundles, and detaches the
                    # shared @local compute node before the cascade. Re-deriving
                    # that here is how the global compute node gets deleted.
                    deletion = await project._delete_with_children(
                        folder="keep" if orphan else "trash", delete_chats=True, harness_index=index
                    )
                    outcome = deletion.get("chat_cleanup") or {"cwd": row["cwd"], "removed_paths": []}
                    outcome["trashed"] = deletion.get("folder_mechanism") is not None
                    outcome["mechanism"] = deletion.get("folder_mechanism")
                    outcome["deleted_children"] = deletion.get("deleted_children", 0)
                else:
                    outcome = await asyncio.to_thread(remove_from_harness, row, index)
                results.append({"project_id": project_id, "ok": True, **outcome})
            except CleanupRefused as refused:
                results.append({"project_id": project_id, "ok": False, "error": str(refused)})
            except Exception as e:  # one bad row must not abort the rest
                logging.exception(f"cleanup failed for {project_id}: {e}")
                results.append({"project_id": project_id, "ok": False, "error": str(e)})

        succeeded = sum(1 for r in results if r["ok"])
        if succeeded:
            # Either action changes what the picker's cached disk scan would find.
            invalidate_project_list_cache()
        return ApiSuccessResponse(data={"results": results, "succeeded": succeeded, "failed": len(results) - succeeded})

    async def _scan_project(self) -> ApiResponse:
        """Scan all resources for a specific project.

        Ported from FlowPad: flowpad/hub/builtin/faas/compute_node.py
        Desktop stub: returns empty project scan result.

        Query params:
            project: Project encoded name (required)
            limit: Max sessions (default 100)

        Returns:
            ApiResponse with project scan data
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        project = request_info.get_param("project")
        if not project:
            return ApiFailResponse(message="project parameter is required")

        limit_str = request_info.get_param("limit")
        limit = int(limit_str) if limit_str else 100
        sessions_str = request_info.get_param("sessions")
        include_sessions = sessions_str != "false"

        try:
            result = await scan_indexer.scan_project_from_indexer(
                project_encoded_name=project,
                session_limit=limit,
                include_sessions=include_sessions,
            )
            return ApiSuccessResponse(data=result)
        except Exception as e:
            logging.exception(f"scan-project failed: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_create_process(self) -> ApiResponse:
        """Create a new idle AgenticProcess on this ComputeNode.

        POST body: { context, result, visible, theme } (same shape as CreateProcessRequest)

        Returns:
            AgenticProcess entity data
        """
        from flow_sdk.builtin.agentic_process import AgenticProcess
        from flow_sdk.builtin.agentic_process.cli_drivers import factory
        from flow_sdk.builtin.agentic_process.cli_drivers.claude import ClaudeAgentOptions
        from flow_sdk.flowpad_types.enums import ProcessKind, WorkerType
        from flow_sdk.request_context.foreground import (
            clear_scoped_read_cache,
            get_scoped_read_cache,
            scoped_read_cache,
        )

        t0 = time.monotonic()
        _read_cache_cm = scoped_read_cache() if get_scoped_read_cache() is None else None
        if _read_cache_cm is not None:
            _read_cache_cm.__enter__()
        try:
            request_info = get_current_request_info()
            owner = request_info.someone_typeid if request_info else None

            body = {}
            if request_info:
                body = await request_info.get_post_data() or {}
            if not isinstance(body, dict):
                body = {}

            context_raw = body.get("context", {})
            if not isinstance(context_raw, dict):
                context_raw = {}

            visible = bool(body.get("visible", False))
            # Palette of the terminal this worker will paint into. This action
            # both creates the process AND spawns its PTY, so the launch happens
            # here — the client's later ``open`` only reattaches and can no
            # longer influence the command line.
            terminal_theme = body.get("theme")
            if terminal_theme not in ("light", "dark"):
                terminal_theme = None
            # Transport intent for the new session: True → interactive PTY
            # (default), False → headless JSON-stream (no PTY/xterm). The UI passes
            # False for a Standard chat tab; omitted → True so every existing
            # caller (tests, automations) keeps today's PTY behaviour.
            pty_mode = bool(body.get("pty_mode", True))
            # Optional first prompt to seed onto the queue BEFORE the visible
            # auto-start below, so the worker boots with it as its launch arg
            # (``_perform_open`` pops the head). Enqueuing here — pre-start —
            # is what makes launch-via-queue deterministic; a post-start enqueue
            # would race the boot and fall back to the stdin path.
            launch_prompt = body.get("launch_prompt")
            # Optional tab title chosen by the launcher (e.g. a conversation's
            # title). Pinned like a user rename so auto-naming never replaces it.
            launch_title = str(body.get("title") or "").strip()
            result_data = body.get("result")

            context_data = dict(context_raw)
            # The app's launch stamp, through the one filter (only "app" survives) — COMMON_UI layer.
            from flow_sdk.builtin.agentic_process.system_prompt import (  # noqa: PLC0415
                LAUNCH_SURFACE_KEY,
                launch_surface_fields,
            )

            context_data.update(launch_surface_fields(context_data.pop(LAUNCH_SURFACE_KEY, None)))
            workdir = context_data.pop("workdir", None)
            project_id = context_data.pop("project_id", None)
            # A chat with no project (`scratch`): run in the instance's chat scratch folder.
            if context_data.pop("scratch", False) and not workdir and not project_id:
                from flow_sdk.builtin.remote_worker_session import chat_scratch_workdir  # noqa: PLC0415

                workdir = str(chat_scratch_workdir())
            # VFS path of the attached entity (trigger, markdown, …); stored on the process for the runs drawer / chat panel queries.
            target_typeid_str = context_data.pop("target_typeid_str", None)
            # Dock view the chat belongs to — the Flowpad Assistant keeps one chat per context.
            context_key = context_data.pop("context_key", None)
            # Lift `process_type` out of `context_data` so it lands on the
            # top-level field declared in the AgenticProcess schema. The
            # `useProcessesForTarget` filter on the chat-panel queries
            # `match: { process_type: 'chat' }` against the top-level field;
            # leaving it nested in `context_data.process_type` makes the chat
            # toolbar's history dropdown show empty even when sessions exist.
            process_type_raw = context_data.pop("process_type", None)
            process_type: ProcessKind | None = None
            if process_type_raw:
                try:
                    process_type = ProcessKind(process_type_raw)
                except (ValueError, TypeError):
                    process_type = None

            fork_session = bool(context_data.pop("fork_session", False))
            resume_session_id = context_data.pop("resume_session_id", None)
            additional_dirs: list[str] = list(context_data.pop("additional_dirs", None) or [])
            # Per-process Flowpad Assistant mount. Set BEFORE the auto-start
            # below so the driver's --add-dir set includes the assistant skills
            # on first launch — lets a worker run in the conversation's own
            # project while still discovering the assistant (no cwd switch to
            # the @flowpad_assistant system project). None inherits the global
            # ServiceConfig default.
            load_flowpad_assistant = context_data.pop("load_flowpad_assistant", None)
            # Provenance links (string TypeIds) to stamp onto the new process's
            # shared_context_entities before save — e.g. the anchor FlowMessage
            # a conversation session is started from.
            shared_context_entities_raw = context_data.pop("shared_context_entities", None) or []

            # Worker selection — accept ``worker_type`` from the AgenticContext
            # so the UI can launch alternate CLI tabs from the same opener flow
            # that spawns Claude. An unknown value is a hard error: silently
            # substituting Claude launches the wrong worker with no signal
            # (e.g. a UI that knows 'copilot' talking to a backend that
            # doesn't), which is far more confusing than a failed request.
            worker_type_raw = context_data.pop("worker_type", None)
            if worker_type_raw is None:
                from flow_sdk.core.capabilities.registry import resolve_default_worker_type

                worker_type_raw = await resolve_default_worker_type()
            try:
                worker_type = WorkerType(worker_type_raw)
            except ValueError:
                # A client naming a worker this backend doesn't have is a client
                # error; without an explicit status_code it would answer 500.
                return ApiFailResponse(message=f"Unknown worker_type: {worker_type_raw!r}", status_code=400)

            # Pre-flight the harness BEFORE anything is persisted, so a provider
            # the machine can't run is refused with a structured 400 instead of
            # failing deep in the spawn (which reached HTTP as a bare 500) and
            # leaving a FAILED row behind for every attempt.
            #
            # ``is_installed`` rather than ``ensure_launchable``: the latter also
            # runs the login probe, which shells out to the vendor CLI uncached,
            # and no subprocess belongs on a per-create request path. This is a
            # lookup in the discovery dict — the same SSOT ``worker_path_env``
            # reads at spawn, so it can never turn away a launch that would have
            # worked. A logged-out harness still fails at launch, where it is
            # latched and reported as it is today.
            #
            # Deliberately gates headless creates too. A standard-mode session
            # with a missing CLI used to be born fine and only break on its first
            # prompt, where the failure rides a 200 stream and no status code can
            # reach the user.
            toplog.log(
                "agentic_process.load",
                "createProcess start worker=%s visible=%s pty_mode=%s project=%s",
                worker_type.value,
                visible,
                pty_mode,
                project_id,
            )
            if not await AgenticProcess.is_installed(worker_type.value):
                from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
                    worker_capability_kind,
                )
                from flow_sdk.core.capabilities.registry import get_capability_registry

                logging.info(f"ComputeNode {self.id} createProcess refused: {worker_type.value} is not installed")
                # The capability spec's name, not the internal ``claude_code``
                # token — this string is shown to the user verbatim.
                harness_name = get_capability_registry().get(worker_capability_kind(worker_type.value)).spec.name
                return _refuse("not_installed", worker_type.value, f"{harness_name} is not installed on this machine.")

            # And the same gate for the OTHER thing a spawn needs: something to
            # run on. Installed is not enough — a harness with no eligible
            # source refuses at spawn, and by then the create has already
            # answered 200. That is the exact failure the install gate above was
            # written for, one question over: the process was born fine and the
            # worker died afterwards, so a vibe prompt sat there with no answer,
            # no error and nothing to click. The person who hit it typed into a
            # chat that never replied.
            #
            # `llm_picker_view` rather than `resolve_llm_endpoint`: it answers for
            # a worker_type + scope, and there is no process here to hand the
            # resolver. Same producer either way — `chosen` IS the resolver's
            # answer, so this can never refuse a launch that would have worked.
            #
            # Local reads only (capability row, stored keys, the memoized
            # endpoint listing) — no subprocess, which is the bar the install
            # gate set for this request path.
            #
            # The scope is the one KNOWABLE here, and it is not quite the spawn's.
            # Rung 1 (``AgenticProcess.llm_endpoint_typeid``) cannot exist yet —
            # ``set_llm_endpoint`` acts on a process that already exists — so
            # nothing is lost there. The one real gap is a process created with
            # no ``project_id`` whose ancestor pins an endpoint: the spawn walks
            # to it, this cannot, and a pin can ADD a candidate (``_apply_constraint``
            # stubs a named hub endpoint the inventory has not heard of). Such a
            # create would be refused here and would have spawned. Every caller
            # that has a project passes it, so this is narrow — but it is a real
            # false refusal, not a theoretical one, and belongs written down.
            from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (  # noqa: PLC0415
                check_unchecked_login,
                llm_picker_view,
            )
            from flow_sdk.schema.data_spec.llm_source_spec import LLMScope  # noqa: PLC0415

            # Creating a process is an action: probe a never-checked login now instead of
            # refusing it -- funding never presumes a login works.
            await check_unchecked_login(worker_type.value)
            funding = await llm_picker_view(worker_type.value, LLMScope(project_id=project_id or ""))
            if getattr(funding, "blocked_code", "") == "budget_not_ready":  # signed in, budget list never fetched: fetch once
                from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints  # noqa: PLC0415

                await fetch_hub_llm_endpoints()
                clear_scoped_read_cache()
                funding = await llm_picker_view(worker_type.value, LLMScope(project_id=project_id or ""))
            toplog.log(
                "agentic_process.load",
                "createProcess preflight done (is_installed + llm_picker_view) ms=%.0f",
                (time.monotonic() - t0) * 1000,
            )
            if funding.chosen is None:
                logging.info(f"ComputeNode {self.id} createProcess refused: {worker_type.value} has no LLM source")
                # The SAME opening sentence ``LLMSourceError`` uses, then the
                # resolver's own top-ranked refusal.
                #
                # Both halves are load-bearing. The reason is what a person can
                # act on and is the sentence the LLM Sources screen shows, so
                # the two cannot disagree about why a box is stuck. The opening
                # is what the FRONTEND reads: `isUnfundedHarness` matches "no
                # usable LLM source" to route this failure to the sources page
                # rather than the install screen, and it is the only signal it
                # gets — the envelope carries no error code. Returning the bare
                # reason made this gate unrecognisable to the routing it exists
                # to feed, and a launch refused for funding landed the user on
                # Capabilities, which can only offer to install a harness they
                # already have.
                reason = funding.blocked or "no source is configured"
                rejected = next((c for c in funding.offers if c.source.reason_code == "key_rejected"), None)
                facts = {"provider": rejected.endpoint.provider, "key_hint": rejected.source.detail} if rejected else {}
                facts["source_name"] = reason.partition("requires endpoint ")[2]
                return _refuse(getattr(funding, "blocked_code", ""), worker_type.value,
                               f"{worker_type.value} has no usable LLM source: {reason}", facts=facts,
                )

            env_vars_raw = context_data.pop("env_vars", None)
            common = {
                "model": context_data.pop("model", None) or None,
                "effort": context_data.pop("effort", None),
                "permission_mode": context_data.pop("permission_mode", "bypassPermissions"),
                "env_vars": dict(env_vars_raw) if isinstance(env_vars_raw, dict) else {},
            }
            agents_json = context_data.pop("agents_json", None)
            output_format = context_data.pop("output_format", None)
            # A ``stream-json`` process is headless by contract (print-mode, no
            # PTY — see ts_sdk agentic-context.ts). ``pty_mode`` defaults True
            # when omitted, so a caller that requests stream-json output but
            # forgets ``pty_mode=False`` would be born PTY-transport and hang:
            # its first queued prompt never drains (``_queue_ready`` withholds
            # cold-start from PTY processes, which expect a dock loader that an
            # invisible worker never gets). Enforce the contract here so no
            # headless caller can strand its worker.
            if output_format == "stream-json":
                pty_mode = False
            if worker_type in (WorkerType.CODEX, WorkerType.COPILOT):
                cli_opts = factory(common, worker_type)
                # Keep Claude-only flags out of the saved context.
                for key in ("chrome", "debug", "worktree"):
                    context_data.pop(key, None)
            else:
                cli_opts = ClaudeAgentOptions(
                    **common,
                    agents_json=agents_json,
                    output_format=output_format,
                    chrome=bool(context_data.pop("chrome", False)),
                    debug=bool(context_data.pop("debug", True)),
                    worktree=bool(context_data.pop("worktree", False)),
                )

            if fork_session and resume_session_id and worker_type not in (WorkerType.CODEX, WorkerType.COPILOT):
                # Codex/Copilot have no fork concept — fall through to plain resume below.
                cli_opts.resume = True
                cli_opts.fork_session_id = resume_session_id
            elif resume_session_id:
                cli_opts.resume = True

            resolved_project = None
            # Resolve project_id from workdir prefix-match when the caller didn't
            # supply one. Otherwise AgenticProcess.get_project() falls back to
            # DB ancestry which returns the user's canonical project — not the
            # UI-active one — causing a project/workdir mismatch on the entity.
            if workdir and not project_id:
                try:
                    from flow_sdk.builtin.project import Project
                    from flow_sdk.fs_store.path_utils import canonical_posix_path, is_indexable_project_folder

                    projects = await Project.get_all()
                    best, best_len = None, 0
                    local_proj = None
                    for p in projects:
                        if getattr(p, "uname", None) == "local":
                            local_proj = p
                        mp = getattr(p, "fs_storage_mount_path", None)
                        if mp and workdir.startswith(str(mp)) and len(str(mp)) > best_len:
                            best, best_len = p, len(str(mp))
                    if best:
                        project_id = best.id
                        resolved_project = best
                    elif (
                        visible
                        and local_proj is not None
                        and process_type != ProcessKind.ANALYSIS
                        and not is_indexable_project_folder(workdir)
                    ):
                        canon_workdir = canonical_posix_path(workdir)
                        exact = next(
                            (
                                p
                                for p in projects
                                if getattr(p, "fs_storage_mount_path", None)
                                and canonical_posix_path(str(p.fs_storage_mount_path)) == canon_workdir
                            ),
                            None,
                        )
                        if exact is not None:
                            project_id = exact.id
                            resolved_project = exact
                        else:
                            # Non-indexable workdir (e.g. a temp folder) with no matching
                            # project: ``get_project()`` will skip minting and fall back
                            # straight to ``@local``. Bind it up front from the list we
                            # already fetched, avoiding an ancestor lookup, a ``@local``
                            # lookup, and a post-save ``project_id`` mutation + tab reconcile.
                            project_id = local_proj.id
                            resolved_project = local_proj
                except Exception:
                    pass

            # Default workdir to the project's mount path when only project_id
            # was supplied. Worktree callers (and any flow that needs a workdir
            # distinct from the project root) keep working because they pass
            # an explicit workdir, which we don't overwrite.
            if project_id and not workdir:
                try:
                    from flow_sdk.builtin.project import Project

                    proj = await Project.get_by_id(project_id)
                    if proj is not None:
                        resolved_project = proj
                        if proj.fs_storage_mount_path:
                            workdir = str(proj.fs_storage_mount_path)
                except Exception:
                    pass

            # When auto-starting (visible=True) with no project or workdir,
            # ``start_pty`` → ``get_project()`` immediately binds ``@local``.
            # Resolving it up front avoids a graph-ancestor lookup + a
            # post-save ``project_id`` mutation (and tab-reconcile query).
            if visible and not project_id and not workdir and process_type != ProcessKind.ANALYSIS:
                try:
                    from flow_sdk.builtin.project import Project

                    local_proj = await Project.get_by_uname("local")
                    if local_proj is not None:
                        project_id = local_proj.id
                        resolved_project = local_proj
                        if local_proj.fs_storage_mount_path:
                            workdir = str(local_proj.fs_storage_mount_path)
                except Exception:
                    pass

            toplog.log(
                "agentic_process.load",
                "createProcess project resolved project=%s ms=%.0f",
                project_id,
                (time.monotonic() - t0) * 1000,
            )
            process = AgenticProcess(
                worker_type=worker_type.value,
                instruction_content="",
                cli_config=cli_opts.to_json(),
                context_data=context_data,
                workdir=workdir,
                visible=visible,
                pty_mode=pty_mode,
                additional_dirs=additional_dirs,
                project_id=project_id or None,
                target_typeid_str=target_typeid_str or None,
                context_key=context_key or None,
                process_type=process_type,
                load_flowpad_assistant=load_flowpad_assistant,
            )
            if resolved_project is not None:
                process._project_entity = resolved_project
            if resume_session_id and not fork_session:
                process.session_id = resume_session_id
            # Stamp provenance links before save so they ride the same write.
            # Invalid / unparseable typeids are skipped — a bad provenance hint
            # must never block a launch.
            if shared_context_entities_raw:
                from flow_sdk.fs_store.type_id import TypeId as _TypeId

                tids = []
                for raw in shared_context_entities_raw:
                    try:
                        tids.append(raw if isinstance(raw, _TypeId) else _TypeId(str(raw)))
                    except Exception:
                        logging.debug(f"createProcess: skipping unparseable shared_context_entity {raw!r}")
                if tids:
                    process.add_shared_context_entities(*tids, via="user")  # what the launch was opened on
            # Fresh visible launches without auxiliary pre-start writes defer the
            # initial AgenticProcess save so ``start_pty`` commits Shell +
            # ComputeNode child edge + AgenticProcess together in ONE SQLite write
            # transaction instead of three separate transactions and four disk writes.
            _defer_initial_save = bool(
                visible
                and not launch_title
                and process_type != ProcessKind.ANALYSIS
                and not (result_data and isinstance(result_data, dict))
                and not (launch_prompt and str(launch_prompt).strip())
            )
            if not _defer_initial_save:
                from flow_sdk.core.entity.entity_model import _VERIFIED_ABSENT

                _absent_token = _VERIFIED_ABSENT.set({str(process.id)})
                try:
                    await process.save(owner)
                finally:
                    _VERIFIED_ABSENT.reset(_absent_token)
            if launch_title:
                try:
                    await process.rename(launch_title)
                except Exception:
                    logging.exception(f"createProcess: failed to set title for {process.id}")
            toplog.log(
                "agentic_process.load",
                "createProcess row saved process=%s ms=%.0f",
                process.id,
                (time.monotonic() - t0) * 1000,
            )

            # ANALYSIS kind: the new process is a child of the entity it
            # analyzes (target_typeid_str) and each joins the other's private
            # context. Best-effort — a missing/surface-scoped target must
            # never block the launch.
            if process_type == ProcessKind.ANALYSIS:
                try:
                    await process.pair_analysis_context(owner)
                except Exception:
                    logging.exception(f"createProcess: analysis pairing failed for {process.id}")

            if result_data and isinstance(result_data, dict):
                try:
                    from flow_sdk.builtin.process_result import ProcessResult

                    result_uname = result_data.get("uname")
                    existing_result = None
                    if result_uname:
                        existing_result = await ProcessResult.get_by_uname(result_uname)

                    result_type = result_data.get("result_type") or result_data.get("resultType")
                    source_session_id = result_data.get("source_session_id") or result_data.get("sourceSessionId")

                    if existing_result:
                        existing_result.agentic_process_id = process.id
                        existing_result.status = "running"
                        existing_result.result_type = result_type
                        existing_result.source_session_id = source_session_id
                        await existing_result.save(owner)
                    else:
                        process_result = ProcessResult(
                            uname=result_uname,
                            agentic_process_id=process.id,
                            status="running",
                            result_type=result_type,
                            source_session_id=source_session_id,
                        )
                        await process_result.save(owner)
                except ImportError:
                    logging.debug("ProcessResult entity not available, skipping result creation")

            logging.info(f"ComputeNode {self.id} created AgenticProcess {process.id}")
            toplog.log(
                "agentic_process.load",
                "createProcess ready to start process=%s ms=%.0f",
                process.id,
                (time.monotonic() - t0) * 1000,
            )

            # Seed the launch prompt onto the queue BEFORE any auto-start. Use
            # the PromptQueue directly (not the enqueue *action*) so we don't
            # schedule a competing drain — the start_pty below drains the head
            # as the launch instruction.
            if launch_prompt and str(launch_prompt).strip():
                try:
                    process.queue.enqueue(str(launch_prompt), source="ui")
                except Exception:
                    logging.exception(
                        f"ComputeNode {self.id} createProcess: failed to seed launch prompt for {process.id}"
                    )

            # Visible (PTY) processes spawn the linked Shell here so the
            # frontend gets a fully-attached row in one round-trip; otherwise
            # the tab strip races a Phase-B refresh and ends up empty.
            #
            # Headless (visible=False) processes manage their lifecycle
            # per-turn via ``headless_prompt`` — pre-spawning a PTY here would
            # claim a session_id without ever writing a JSONL, leaving the
            # next ``/prompt`` to land on a stale session and emit nothing.
            if visible:
                from flow_sdk.request_context.foreground import get_scoped_read_cache

                _pending_cache = get_scoped_read_cache() if _defer_initial_save else None
                _pending_key = ("pending_new_entity", process.get_type().lower(), str(process.id))
                if _pending_cache is not None:
                    _pending_cache[_pending_key] = process
                try:
                    start_resp = await process.start_pty(
                        visible=visible,
                        terminal_theme=terminal_theme,
                        _already_fresh=True,
                        _initial_save_owner=owner if _defer_initial_save else None,
                        _defer_initial_save=_defer_initial_save,
                    )
                except Exception as start_err:
                    if _defer_initial_save and not process.exist_in_db:
                        try:
                            await process.save(owner)
                        except Exception:
                            pass
                    logging.exception(f"ComputeNode {self.id} createProcess start error for {process.id}: {start_err}")
                    return _start_failure_response(
                        start_err,
                        worker_type.value,
                        ApiFailResponse(message=f"Process {process.id} created but failed to start: {start_err}"),
                    )
                finally:
                    if _pending_cache is not None:
                        _pending_cache.pop(_pending_key, None)

                if isinstance(start_resp, ApiFailResponse):
                    # ``_perform_open`` returns its failure with no status_code
                    # (⇒ 500). Classify the latched reason so a harness that
                    # vanished between the pre-flight and the spawn still reads
                    # as a client error the UI can act on.
                    return _start_failure_response(start_resp.message or "", worker_type.value, start_resp)
            elif launch_prompt and str(launch_prompt).strip():
                # Headless launch (visible=False) with a seeded first prompt: PTY
                # drains the queue head via ``start_pty`` above, but headless has no
                # PTY — so kick the drain explicitly. Fire-and-forget (same wrapper
                # ``_enqueue_action`` uses) so the createProcess response never
                # blocks on the turn; it also logs any drain-task exception.
                process._schedule_queue_drain("enqueue")

            toplog.log(
                "agentic_process.load",
                "createProcess done process=%s ms=%.0f",
                process.id,
                (time.monotonic() - t0) * 1000,
            )
            data = process.model_dump(mode="json")
            # ``pty_pid`` is not an AgenticProcess field, but the legacy
            # identity-only response exposed it. Keep the key additively while
            # returning the full authoritative entity projection.
            data.setdefault("pty_pid", getattr(process, "pty_pid", None))
            return ApiSuccessResponse(data=data)

        except Exception as e:
            logging.exception(f"ComputeNode {self.id} createProcess error: {e}")
            toplog.log(
                "agentic_process.load", "createProcess failed ms=%.0f error=%s", (time.monotonic() - t0) * 1000, e
            )
            return ApiFailResponse(message=str(e))
        finally:
            if _read_cache_cm is not None:
                _read_cache_cm.__exit__(None, None, None)

    async def _scan_upsert_session_process(self) -> ApiResponse:
        """Thin POST wrapper — reads body params and delegates to the shared impl.

        Idempotent on ``session_id``. Frontend callers are expected to use
        ``terminals/get_by_worker_id/<id>`` (which auto-discovers worker_type);
        this POST endpoint remains for backend-internal callers and tests.

        POST body (camelCase):
            sessionId:  str           — session/thread ID
            workdir:    str | None    — working directory
            projectId:  str | None    — project ID for context
            workerType: str | None    — a vendor key (``VENDOR_KEYS``); default "claude"
            theme:      str | None    — "light" | "dark", palette to pin on the spawn

        Returns: ApiSuccessResponse with the full AgenticProcess entity dict.
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        body = await request_info.get_post_data()
        if not isinstance(body, dict):
            return ApiFailResponse(message="Invalid request body (expected JSON object)")

        session_id = body.get("sessionId")
        if not session_id:
            return ApiFailResponse(message="sessionId is required")

        theme = body.get("theme")
        return await self._upsert_session_process_impl(
            session_id=session_id,
            workdir=body.get("workdir"),
            project_id=body.get("projectId"),
            worker_type_raw=(body.get("workerType") or "claude").lower(),
            terminal_theme=theme if theme in ("light", "dark") else None,
            launch_surface=body.get("launch_surface"),
        )

    async def _upsert_session_process_impl(
        self,
        session_id: str,
        workdir: str | None,
        project_id: str | None,
        worker_type_raw: str,
        *,
        session_rec=None,
        terminal_theme: str | None = None,
        launch_surface: str | None = None,
    ) -> ApiResponse:
        """Find or create an AgenticProcess for ``session_id``.

        Resolves session record on disk, heals an existing
        AgenticProcess if one matches ``session_id``, otherwise creates a new
        one and atomically spawns its Shell + PTY. Returns the full entity
        dict so callers can hydrate the frontend cache without a follow-up
        ``getById``.

        ``session_rec`` may be passed pre-resolved (e.g. from the worker-id
        sub-path that already located it) to skip a redundant disk scan.
        """
        from flow_sdk.builtin.agentic_process import AgenticProcess
        from flow_sdk.builtin.agentic_process.naming.state import SessionNameState
        from flow_sdk.flowpad_types.enums import WorkerType

        request_info = get_current_request_info()

        try:
            # Any spelling ``VENDORS`` knows; an unlisted vendor is claude, the
            # documented default (a ternary chain here once made "unknown" and
            # "claude" the same branch and mis-attributed opencode sessions).
            vendor = vendor_or_none(worker_type_raw) or vendor_for("claude")
            cli_factory_key, wt_enum = vendor.key, WorkerType(vendor.worker_type)

            # Resolve workdir + project_id from the session record.
            # Transcript cwd is the authoritative restore location; project_id is
            # derived from it so worktrees / nested checkouts don't collapse into
            # the active dock project.
            try:
                from flow_sdk.builtin.project import Project

                if session_rec is None:
                    session_rec, _ = _resolve_session_record(session_id, hint=cli_factory_key)

                if session_rec:
                    rec_cwd = getattr(session_rec, "cwd", None)
                    if rec_cwd and not workdir:
                        workdir = rec_cwd

                if workdir:
                    project = await Project.recover_by_path(workdir)
                    if project:
                        project_id = project.id
            except Exception:
                logging.debug(
                    "ComputeNode %s upsertSessionProcess session context resolve failed for %s",
                    self.id,
                    session_id,
                    exc_info=True,
                )

            # Try to find existing process by session_id
            process = await AgenticProcess.get_by_session_id(session_id)
            if process:
                changed = False
                context_data = dict(process.context_data or {})
                # Track which fields actually moved so we can mirror exactly
                # those changes into context_data and the linked Shell —
                # honouring the binding freeze on session-bound processes.
                workdir_bound = False
                project_bound = False
                if workdir and process.workdir != workdir:
                    process.workdir = workdir
                    if process.workdir == workdir:
                        workdir_bound = True
                        changed = True
                if project_id and process.project_id != project_id:
                    if process._bind_project_id(project_id):
                        project_bound = True
                        changed = True
                if workdir_bound and context_data.get("workdir") != workdir:
                    context_data["workdir"] = workdir
                if project_bound and context_data.get("project_id") != project_id:
                    context_data["project_id"] = project_id
                if changed:
                    process.context_data = context_data
                    await process.save()
                await process.reconcile_name()
                # Only propagate to the linked Shell for fields that actually
                # moved on the process — otherwise the Shell would silently
                # drift away from a frozen process binding.
                if process.shell_id and (workdir_bound or project_bound):
                    try:
                        from flow_sdk.builtin.shell import Shell

                        shell = await Shell.get_by_id(process.shell_id)
                        shell_changed = False
                        if shell and workdir_bound and shell.workdir != workdir:
                            shell.workdir = workdir
                            shell_changed = True
                        if shell and project_bound and shell.project_id != project_id:
                            shell.project_id = project_id
                            shell_changed = True
                        if shell and shell_changed:
                            await shell.save()
                    except Exception:
                        logging.debug(
                            "ComputeNode %s upsertSessionProcess shell context heal failed for %s",
                            self.id,
                            process.id,
                            exc_info=True,
                        )
                # Reattach shell + flip visible so the tab strip surfaces the row.
                start_data = None
                if not process.shell_id or not process.visible:
                    try:
                        start_resp = await process.start_pty(visible=True, terminal_theme=terminal_theme)
                    except Exception as start_err:
                        logging.exception(
                            f"ComputeNode {self.id} upsertSessionProcess heal-start error for {process.id}: {start_err}"
                        )
                        return ApiFailResponse(message=f"Process {process.id} found but failed to start: {start_err}")
                    if isinstance(start_resp, ApiFailResponse):
                        return start_resp
                    start_data = getattr(start_resp, "data", None)
                get_by_id = getattr(AgenticProcess, "get_by_id", None)
                if callable(get_by_id):
                    refreshed = await get_by_id(process.id)
                    if refreshed is not None:
                        process = refreshed
                data = process.model_dump(mode="json")
                if isinstance(start_data, dict):
                    for key in ("shell_id", "pty_id", "session_id"):
                        if start_data.get(key) and not data.get(key):
                            data[key] = start_data[key]
                return ApiSuccessResponse(data=data)

            # Create new process directly on this compute node
            owner = request_info.someone_typeid if request_info else None

            # Default workdir to the project's mount path when only project_id
            # was supplied. Worktree callers pass their own workdir and aren't
            # affected. (Rule 2: at create-time the binding is project-rooted
            # unless the caller explicitly overrides.)
            if project_id and not workdir:
                try:
                    from flow_sdk.builtin.project import Project  # noqa: PLC0415

                    proj = await Project.get_by_id(project_id)
                    if proj is not None and proj.fs_storage_mount_path:
                        workdir = str(proj.fs_storage_mount_path)
                except Exception:
                    pass

            # Backend-internal callers may upsert a synthetic session id before
            # any worker transcript exists. There is no authoritative cwd to
            # restore, so bind it to the local project instead of failing the
            # route before the process can be materialized.
            if not workdir and session_rec is None:
                try:
                    from flow_sdk.builtin.project import Project  # noqa: PLC0415

                    local_project = await Project.get_by_uname("local")
                    if local_project is not None and local_project.fs_storage_mount_path:
                        workdir = str(local_project.fs_storage_mount_path)
                        project_id = project_id or local_project.id
                except Exception:
                    pass

            # Defense-in-depth: a resumed session must restore into its
            # original cwd. Creating the process without one would let
            # get_project() bind an arbitrary ancestor project and bake a
            # cwd-mismatched `--resume` into cmd_line — the worker then
            # crash-loops ("No conversation found") under the wrong project.
            # Fail loudly instead of guessing.
            if not workdir:
                return ApiFailResponse(
                    message=(
                        f"Session {session_id} resolved but its working "
                        "directory is unknown — cannot restore it into a project."
                    )
                )

            from flow_sdk.builtin.agentic_process.system_prompt import launch_surface_fields  # noqa: PLC0415

            context_data = {"workdir": workdir, **launch_surface_fields(launch_surface)}
            if project_id:
                context_data["project_id"] = project_id

            process = AgenticProcess(
                session_id=session_id,
                worker_type=wt_enum,
                use_worker_history=True,
                context_data=context_data,
                project_id=project_id or None,
                workdir=workdir or None,
                visible=True,
                naming_state=SessionNameState(),
            )
            await process.save(owner=owner)
            await process.reconcile_name()

            logging.info(
                f"ComputeNode {self.id} upserted AgenticProcess {process.id} for "
                f"session {session_id} worker_type={cli_factory_key} (created). "
                f"session_id on saved object={process.session_id}"
            )

            # Set resume flag if transcript exists on disk.
            # Once resume=True is stored we skip this check on subsequent calls.
            if not process.cli_config.get("resume") and session_rec is not None:
                from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
                    factory as _cli_factory,
                )

                _cmd = _cli_factory(process.cli_config, worker_type=cli_factory_key)
                _cmd.resume = True
                # Every vendor but claude needs the id passed as the cli
                # session_id for resume (claude reads it off process.session_id
                # at args-build time). Keyed on "not claude" rather than an
                # enumeration, so a new vendor resumes correctly by default
                # instead of silently losing its --session flag.
                if cli_factory_key != "claude":
                    _cmd.session_id = session_id
                process.cli_config = _cmd.to_json()
                # workdir is guaranteed by the create-time guard above — no
                # rec_cwd backfill needed here anymore.
                await process.save()

            # Atomic: spawn the linked Shell + PTY before returning so the
            # frontend gets a fully-attached row in one round-trip — same
            # pattern as `_scan_create_process`. Without this the resumed
            # AgenticProcess has no shell_id, is filtered out of the visible
            # tab strip, and the route loader silently snaps to a fallback.
            try:
                start_resp = await process.start_pty(visible=True, terminal_theme=terminal_theme)
            except Exception as start_err:
                logging.exception(
                    f"ComputeNode {self.id} upsertSessionProcess start error for {process.id}: {start_err}"
                )
                return ApiFailResponse(message=f"Process {process.id} created but failed to start: {start_err}")

            if isinstance(start_resp, ApiFailResponse):
                return start_resp

            get_by_id = getattr(AgenticProcess, "get_by_id", None)
            if callable(get_by_id):
                refreshed = await get_by_id(process.id)
                if refreshed is not None:
                    process = refreshed
            data = process.model_dump(mode="json")
            start_data = getattr(start_resp, "data", None)
            if isinstance(start_data, dict):
                for key in ("shell_id", "pty_id", "session_id"):
                    if start_data.get(key) and not data.get(key):
                        data[key] = start_data[key]
            return ApiSuccessResponse(data=data)

        except Exception as e:
            logging.exception(f"ComputeNode {self.id} upsertSessionProcess error: {e}")
            return ApiFailResponse(message=str(e))

    async def _scan_get_by_worker_id(self, worker_id: str) -> ApiResponse:
        """Auto-discover worker_type, upsert, return ready-to-use AgenticProcess.

        Single round-trip resolver: caller passes the worker/session/thread id
        and optionally a ``worker_type`` query hint (``claude``, ``codex``, or
        ``copilot``)
        to skip the other backend's disk scan. On hit, delegates to the
        shared upsert impl, forwarding the already-resolved record so the
        impl doesn't re-scan.
        """
        request_info = get_current_request_info()
        hint_raw = (
            (request_info.get_param("worker_type") or request_info.get_param("workerType") or "")
            if request_info
            else ""
        )
        hint = hint_raw.lower() or None
        if hint and hint not in VENDOR_KEYS:
            return ApiFailResponse(message=_bad_worker_type(hint_raw), status_code=400)

        session_rec, worker_type = _resolve_session_record(worker_id, hint=hint)
        if session_rec is None:
            # Disk lookup miss — fall back to an existing AgenticProcess that
            # already carries this session_id. This covers the bookmark flow:
            # the worker assigns a session UUID at startup (we stamp it on the
            # process entity), but the on-disk JSONL only appears after the
            # first turn. Resuming via a bookmark created before the first
            # turn would otherwise 404. Heal directly from the entity DB so
            # the navigation works.
            from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

            existing = await AgenticProcess.get_by_session_id(worker_id)
            if existing:
                return ApiSuccessResponse(data=existing.model_dump())

            # A miss is a valid ANSWER, not an error: "no session carries this id".
            # `AgenticProcess.getByWorkerId` already maps this to `null` and its
            # callers (status indicators, shell/worker deep-link recovery) treat
            # `null` as "nothing to resume". Answering 404 made the browser log
            # `Failed to load resource: 404` before any client code ran, so the
            # miss could never be handled quietly — the same reason the caller
            # had to grow a `wf_`-prefix short-circuit to dodge "a guaranteed
            # 404". 4xx is reserved for a request that is actually malformed.
            return ApiSuccessResponse(data=None)

        # Palette of the terminal this session is being adopted into. A query
        # hint here, not a body field: this is the GET the frontend actually
        # uses (``AgenticProcess.getByWorkerId``), and the impl below SPAWNS a
        # visible PTY — so this is a real terminal launch, not a headless one.
        theme_hint = (request_info.get_param("theme") if request_info else None) or None
        return await self._upsert_session_process_impl(
            session_id=worker_id,
            workdir=None,
            project_id=None,
            worker_type_raw=worker_type,
            terminal_theme=theme_hint if theme_hint in ("light", "dark") else None,
            session_rec=session_rec,
            launch_surface=request_info.get_param("launch_surface") if request_info else None,
        )

    async def _scan_find_session(self) -> ApiResponse:
        """Look up a session by id across Claude, Codex, and Copilot on-disk history.

        Pure read-only resolver: returns the descriptor a caller needs to render
        the transcript and open the session, without creating an AgenticProcess.

        Query params (camelCase or snake_case both accepted via get_param):
            session_id: required — UUID/thread id.
            worker_type: optional — "claude" | "codex" | "copilot" to skip other lookups.

        Returns ApiSuccessResponse with:
            session_id, worker_type, transcript_path, cwd, project_id, session_name.

        Returns ApiFailResponse(status_code=404) when not found in either history.
        """
        from flow_sdk.builtin.project import Project

        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        session_id = request_info.get_param("session_id") or request_info.get_param("sessionId")
        if not session_id:
            return ApiFailResponse(message="session_id is required", status_code=400)

        worker_hint_raw = request_info.get_param("worker_type") or request_info.get_param("workerType") or ""
        worker_hint = worker_hint_raw.lower() or None
        if worker_hint and worker_hint not in VENDOR_KEYS:
            return ApiFailResponse(message=_bad_worker_type(worker_hint_raw), status_code=400)

        try:
            rec, worker_type = _resolve_session_record(session_id, hint=worker_hint)
            if rec is None:
                return ApiFailResponse(
                    message=f"Session {session_id} not found in Claude, Codex, or Copilot history",
                    status_code=404,
                )

            cwd = getattr(rec, "cwd", None) or None
            transcript_path = getattr(rec, "jsonl_path", None) or getattr(rec, "source_file", None) or None
            from flow_sdk.builtin.worker_history import get_worker_session_name

            session_name = await get_worker_session_name(
                worker_type,
                session_id,
                jsonl_path=Path(transcript_path) if transcript_path else None,
                prompt_fallback=True,
            )

            project_id: str | None = None
            if cwd:
                try:
                    project = await Project.recover_by_path(cwd)
                    if project:
                        project_id = project.id
                except Exception:
                    logging.debug(
                        "ComputeNode %s findSession project recover failed for %s",
                        self.id,
                        session_id,
                        exc_info=True,
                    )

            return ApiSuccessResponse(
                data={
                    "session_id": session_id,
                    "worker_type": worker_type,
                    "transcript_path": str(transcript_path) if transcript_path else None,
                    "cwd": cwd,
                    "project_id": project_id,
                    "session_name": session_name,
                }
            )

        except Exception as e:
            logging.exception(f"ComputeNode {self.id} findSession error: {e}")
            return ApiFailResponse(message=str(e))
