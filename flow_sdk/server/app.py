#!/usr/bin/env python3
"""
Local FastAPI server for Flow CLI.

This module initializes the FastAPI app using the FlowServer builder
and includes all app-specific route modules.
"""

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

# Track startup timing
_startup_times = {"module_import_start": time.time()}

import logging

import psutil
import uvicorn

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s:%(name)s:%(message)s")
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from flow_sdk.cli.config_manager import get_config_value, setup_defaults

from . import state

# ── Load entities & actions BEFORE importing routes (resolves circular deps) ──
_startup_times["before_build"] = time.time()

from flow_sdk import boot_progress
from flow_sdk.core.loaders import load_actions, load_entities

boot_progress.set_phase("entities")
load_entities()
load_actions()
boot_progress.set_phase("app")

# Run the declarative type-info registrations (register_all) at import time so
# per-type TypeInfo extras — icon/browseable/creatable authored in
# flow_sdk/schema/type_info/*.py — are present before the first bootstrap.
# Entities self-register via their metaclass on import; this import's side
# effect is what lands the declarative metadata (icons, etc.).
import flow_sdk.fs_store.indexer.registrations  # noqa: E402, F401
from flow_sdk.server import FlowServer

from .routes import (
    activity_router,
    agent_records_router,
    agents_router,
    ask_router,
    asset_share_router,
    assets_router,
    auth_router,
    browser_profiles_router,
    capabilities_router,
    cloud_router,
    data_source_webhook_router,
    debug_router,
    dep_graph_router,
    detection_router,
    directory_router,
    display_router,
    docs_graph_router,
    favorites_router,
    git_router,
    graph_workflows_router,
    headless_turn_router,
    hooks_router,
    ingest_router,
    journeys_router,
    kinds_router,
    cards_router,
    markdown_index_router,
    navigate_router,
    network_errors_router,
    privacy_router,
    project_router,
    pty_stream_router,
    runs_router,
    search_router,
    semantic_checker_router,
    shell_router,
    snippet_router,
    subgraph_router,
    tags_router,
    testing_router,
    toplog_router,
    transcripts_router,
    ui_router,
    version_router,
    watch_router,
    webhook_api_router,
    websocket_router,
    worldview_router,
)


#: Holds the background warm-up task, so it is not garbage-collected while it runs.
_WARM_TASKS: set = set()


async def _on_server_startup():
    """Write server.json for discovery by hooks/CLI and start cron scheduler."""
    from flow_sdk import context
    from flow_sdk.builtin.process_lifecycle import clear_backend_restart_request
    from flow_sdk.config import set_server_info
    from flow_sdk.db.drivers.sqlite.connection import get_database_path
    from flow_sdk.instance_settings import get_instance_settings

    from .startup import server_launched_by

    context.mark_server_process()
    settings = get_instance_settings()
    clear_backend_restart_request()

    # Code running in the backend that calls a local backend with urllib (the in-app diagnose's health
    # check) presents the gate token, like the CLI and the monitor do.
    from flow_sdk.instance_settings.cookie_gate import install_gate_opener

    install_gate_opener()

    # Establish local identities before background services use them. The full
    # bootstrap payload (JSON schemas for every entity type) is built lazily on
    # first ``GET /api/v1/graph/bootstrap`` off the event loop so cold boot can
    # bind and answer ``/health/status`` without stalling.
    from flow_sdk.server.routes.bootstrap import _ensure_local_entities

    await _ensure_local_entities()

    # An IT session a dead backend left mid-run leaves its throwaway folder behind; nothing of it may stay.
    try:
        from flow_sdk.core.compute.it_session import sweep_leftovers  # noqa: PLC0415

        sweep_leftovers()
    except Exception:
        logging.getLogger(__name__).exception("IT session leftovers could not be swept")

    # Start putting activity progress on the socket. Installed HERE rather than at import
    # time because the emitter captures the running loop to defer its coalesced flushes
    # onto — at import there is no loop, and every tick would silently go nowhere.
    try:
        from flow_sdk.activity.emit import install as _install_activity_emitter

        _install_activity_emitter()
    except Exception as _e:  # noqa: BLE001 — progress reporting never blocks a boot
        print(f"  Activity emitter: failed to install ({_e})")
    print(f"  Database path: {get_database_path()}")

    # Development: mirror all logs to a file on disk in addition to the
    # console, so a session can be inspected after the fact. No-op in prod.
    try:
        from flow_sdk.service_log import init_dev_file_logging

        _dev_log = init_dev_file_logging()
        if _dev_log:
            print(f"  Dev file log: {_dev_log}")
    except Exception as _e:  # noqa: BLE001
        print(f"  Dev file log: failed to init ({_e})")

    set_server_info(
        {
            "port": settings.port,
            "server_pid": os.getpid(),
            "server_create_time": psutil.Process(os.getpid()).create_time(),
            "generation": os.environ.get("FLOWPAD_SERVICE_GENERATION"),
            "launched_by": server_launched_by(),
        }
    )
    print(f"  server.json:   {settings.server_json_path}")
    if os.environ.get("FLOWPAD_SKIP_LOCK", "").lower() == "true":
        print("  singleton lock: skipped (FLOWPAD_SKIP_LOCK=true)")

    # Before the first listener, thread or task below: a lift may write through its own connection, ON the
    # loop. A task of this loop holding the write lock could then never commit, and both would wait until
    # SQLite gives up (every start froze for 16 s, 2026-12). Nothing may read a row ahead of its lift either.
    await _run_boot_lifts()

    # A previously enabled direct callback keeps its port across restarts.
    from flow_sdk.server import webhook_listener

    try:
        await webhook_listener.restore()
    except Exception:
        logging.getLogger(__name__).exception("Direct webhook listener could not start")

    # A web app's lifecycle record left mid-run by the previous backend is settled from what runs now, never
    # by redoing its work (``core/webapp/coordinator.adopt_on_start``).
    try:
        from flow_sdk.core.webapp.coordinator import adopt_on_start  # noqa: PLC0415

        adopt_on_start()
    except Exception:
        logging.getLogger(__name__).exception("Web app lifecycle records could not be settled")

    # The two audience doors — one listener per audience a browser can enter this box by.
    from flow_sdk.server import audience_listener

    try:
        await audience_listener.start()
    except Exception:
        logging.getLogger(__name__).exception("Audience listeners could not start")

    # Seed system Capability rows (claude/codex/chrome + the Default-harness
    # reference). The generic graph routes hit the DB directly — they never
    # pass through Capability.get_all's lazy ensure_seeded — so a fresh
    # instance must seed deterministically at boot.
    try:
        from flow_sdk.builtin.capability import Capability

        await Capability.ensure_seeded()
    except Exception as _e:  # noqa: BLE001
        print(f"  Capability seed: failed ({_e})")

    # Seed the shipped tag vocabulary as system Tag entities (the taxonomy
    # catalog IS the entities — no separate registry). Idempotent: uuid5 ids
    # converge on re-runs; user tags are never touched.
    try:
        from flow_sdk.builtin.tag import seed_system_tags

        _tag_rows = await seed_system_tags()
        print(f"  Tag seed: {_tag_rows} row(s) written")
    except Exception as _e:  # noqa: BLE001
        print(f"  Tag seed: failed ({_e})")

    # Reconcile orphaned headless workers BEFORE serving: a restart kills the
    # previous backend's child workers, but their ``visible=false`` records keep
    # status=RUNNING and would show as phantom "Background" agents in the footer
    # chip. Stamp them STOPPED now (pure DB writes — no spawn — so the first
    # bootstrap is already clean). Visible PTYs are handled by the recovery
    # watchdog below, not here.
    try:
        from flow_sdk.server.pty_recovery import reconcile_orphaned_workers

        await reconcile_orphaned_workers()
        print("  Orphaned-worker reconcile: done")
    except Exception as _e:  # noqa: BLE001
        print(f"  Orphaned-worker reconcile: failed ({_e})")

    # Search uses FTS5 (built into SQLite) — no external index needed.
    print("  Search index: FTS5 (SQLite built-in)")

    # Start cron job scheduler
    try:
        from flow_sdk.server.scheduler import start_scheduler

        start_scheduler()
        print("  Cron scheduler: started")
    except Exception as e:
        print(f"  Cron scheduler: failed to start ({e})")

    from flow_sdk.builtin.data_source import on_status_moved
    from flow_sdk.ingest.poller import read_once_active

    on_status_moved(read_once_active)

    # Arm backend→app tag forwarding (unified event bus — docs/flow-events.md).
    try:
        from flow_sdk.tags.ws_forward import start_tag_forwarding

        start_tag_forwarding()
        print("  Tag forwarding: armed")
    except Exception as _e:  # noqa: BLE001
        print(f"  Tag forwarding: failed to arm ({_e})")

    await _seed_service_triggers()
    await _prune_orphan_scheduler_jobs()
    await _prune_fileless_data_sources()
    await _migrate_list_configs()
    await _prune_retired_type_rows()
    await _prune_web_delivery_rows()
    _start_event_runtimes()
    await _start_fsop_watcher()
    await _start_transcript_streamer()

    await _start_pty_parked_reaper()

    # Uvicorn opens the port when this function returns. Everything above is what a request or an event
    # may rely on from the first one: rows seeded, triggers and subscriptions armed. The rest follows.
    global _AFTER_BIND_TASK
    await _stop_after_bind()
    _AFTER_BIND_TASK = asyncio.create_task(_start_after_bind(), name="startup-after-bind")
    _AFTER_BIND_TASK.add_done_callback(_log_after_bind_failure)


#: The part of the startup that runs once the port is open. Held so a shutdown can end it first.
_AFTER_BIND_TASK: asyncio.Task[None] | None = None


def _log_after_bind_failure(task: asyncio.Task[None]) -> None:
    """Nobody awaits these steps: without this, a server missing its later services would look healthy."""
    if not task.cancelled() and (error := task.exception()) is not None:
        logging.getLogger(__name__).error("Startup after the bind stopped: later steps did not run", exc_info=error)


async def _stop_after_bind() -> None:
    """End a startup still in progress, so it starts nothing behind the shutdown that follows."""
    global _AFTER_BIND_TASK
    task, _AFTER_BIND_TASK = _AFTER_BIND_TASK, None
    if task is None or task.done():
        return
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


#: How long the steps after the bind leave the machine to the first page.
FIRST_PAGE_WAIT_S = 3.0


async def _wait_for_first_page() -> None:
    """Until the first bootstrap is answered: it builds every type's schema, and the steps after the bind would
    slow it down. A server no page opens goes on after ``FIRST_PAGE_WAIT_S``."""
    from flow_sdk.server.routes.bootstrap import first_bootstrap_served

    try:
        await asyncio.wait_for(first_bootstrap_served.wait(), timeout=FIRST_PAGE_WAIT_S)
    except asyncio.TimeoutError:
        pass


async def _start_bus_sources() -> None:
    """Subscribe the sources the bus tells to pull now: the Tasks channel, the calendar, conversations."""
    try:
        from flow_sdk.ingest import bus_sources

        bus_sources.start()
    except Exception:
        logging.getLogger(__name__).exception("Bus sources: start failed")


async def _start_after_bind() -> None:
    """The startup steps no request waits for, in order: the local person's own channels, then the warmers."""
    await _wait_for_first_page()
    # Both load every shipped driver, and neither misses what came before: the agent server reconciles from the
    # rows, a source reads at its next poll what the bus did not tell it.
    await _start_agent_server()
    await _start_bus_sources()
    await _ensure_own_channels()

    from flow_sdk.fs_store.operations.record_retention import run_old_record_cleanup

    threading.Thread(target=run_old_record_cleanup, daemon=True, name="old-record-cleanup").start()

    await _start_notification_scanner()

    # Discover capability values in the background (every restart). The env
    # probe runs in a separate subprocess with a hard cap — nothing blocks
    # startup; values land in the discovery dict + entity rows when ready.
    try:
        import asyncio as _asyncio_disc

        from flow_sdk.core.capabilities.discovery import run_discovery
        from flow_sdk.core.capabilities.mcp import reconcile_mcp_capabilities

        async def _discover_after_recovery():
            from flow_sdk.server.routes.bootstrap import ensure_secret_recovery

            await ensure_secret_recovery()
            await run_discovery()
            # The sweep is what fills the status record (installed, login); a page already open
            # read it before the sweep landed, so say it changed.
            from flow_sdk.core.status import publish_status_changed

            publish_status_changed()

        async def _check_cli_updates():
            # Off the startup path: a slow or offline registry holds nothing.
            from flow_sdk.core.capabilities.latest_version import refresh_latest_versions
            from flow_sdk.core.status import publish_status_changed

            try:
                if await refresh_latest_versions():
                    publish_status_changed()
            except Exception as exc:  # noqa: BLE001
                print(f"  CLI update check: failed ({exc})")

        _asyncio_disc.create_task(_discover_after_recovery(), name="capability-discovery")
        _asyncio_disc.create_task(_check_cli_updates(), name="cli-update-check")
        # Mint MCP-server capabilities (<service>.mcp.<worker_type>) from the
        # indexed records so they exist after boot.
        _asyncio_disc.create_task(reconcile_mcp_capabilities(), name="mcp-capability-reconcile")
        print("  Capability discovery: started (background)")
    except Exception as _e:  # noqa: BLE001
        print(f"  Capability discovery: failed to start ({_e})")

    # PTY recovery watchdog: respawn a visible session whose worker died, but only
    # while a live UI is watching it (on-demand — never a global sweep, which would
    # exhaust the pty device pool). Periodic, so a worker that crashes mid-session
    # in an open UI is respawned; at boot nothing is watched, so restart recovery
    # lands on the first tick after a client re-watches. Background — startup never
    # blocks; recovered sessions push a ``recovered`` event on (re)watch.
    try:
        import asyncio as _asyncio_pty

        from flow_sdk.server.pty_recovery import start_recovery_task

        _asyncio_pty.create_task(start_recovery_task(), name="pty-recovery")
        print("  PTY recovery: started (background, periodic)")
    except Exception as _e:  # noqa: BLE001
        print(f"  PTY recovery: failed to start ({_e})")

    # The transcript caches a restart emptied: filled in the background so the first send is not a cold read.
    try:
        import asyncio as _asyncio_warm

        from flow_sdk.builtin.agentic_process import transcript_cache

        _WARM_TASKS.add(_asyncio_warm.create_task(transcript_cache.warm(), name="transcript-cache-warm"))
        print("  Transcript cache warm-up: started (background)")
    except Exception as _e:  # noqa: BLE001
        print(f"  Transcript cache warm-up: failed to start ({_e})")

    # The channels a person installed: offered under "Add a channel" as before the restart.
    try:
        import asyncio as _asyncio_channels

        from flow_sdk.builtin.data_driver import DataDriver

        _WARM_TASKS.add(_asyncio_channels.create_task(DataDriver.load_installed(), name="installed-channels"))
        print("  Installed channels: loading (background)")
    except Exception as _e:  # noqa: BLE001
        print(f"  Installed channels: failed to start loading ({_e})")

    await _start_cloud_ws_listener()
    await _start_remote_control_worker()
    await _start_keep_alive_loop()
    await _start_session_expiry_loop()
    await _start_stream_inbox_catchup()
    await _start_system_content_index()
    await _start_app_ready_signal()
    # Last, so worker starts do not compete with the rest of startup: carry on what the restart cut.
    from flow_sdk.request_context.detached import create_detached_task
    from flow_sdk.server.pty_recovery import resume_cut_sessions

    create_detached_task(resume_cut_sessions(), name="resume-cut-sessions")


async def _start_keep_alive_loop() -> None:
    """Spawn the once-a-minute keep-alive reporter (``flow_sdk/compute/keep_alive.py``).

    Started on every instance: the hub assigns a node id after boot, and until it
    does -- on a desktop, forever -- each tick is a config read and nothing else.
    """
    import asyncio as _asyncio

    from flow_sdk.compute.keep_alive import run_keep_alive_loop

    _asyncio.create_task(run_keep_alive_loop(), name="keep-alive")


async def _start_session_expiry_loop() -> None:
    """Spawn the live-session length-cap sweep (``run_session_expiry_loop``)."""
    import asyncio as _asyncio

    from flow_sdk.app.actions.execute_prompt import run_session_expiry_loop

    _asyncio.create_task(run_session_expiry_loop(), name="live-session-expiry")


async def _start_app_ready_signal() -> None:
    """Spawn the detached `app.ready` emitter. Never blocks startup."""
    try:
        import asyncio as _asyncio

        _asyncio.create_task(_app_ready_signal(), name="app-ready-signal")
        print("  App-ready signal: scheduled (background)")
    except Exception:
        logging.getLogger(__name__).exception("App-ready signal: failed to start")


#: The startup pass that tells hosted datasets where their rows are (held so it is not collected).
_HOSTED_REFRESH: set = set()


async def _app_ready_signal() -> None:
    """Emit ``app.ready`` once this boot, when the app is genuinely usable.

    The four steps below are ordered, and the order is the whole design.

    1. ``first_bootstrap_served`` — "ready" means somebody asked for their
       world, not merely that the port is open. Only ``/api/v1/graph/bootstrap``
       sets it, so a health probe does not count.
    2. Await the system-content index. A wizard shipped in a system project is
       discovered ONLY by that detached walk.
    3. Reconcile the wizard triggers, so anything the walk just found is armed.
    4. Emit.

    Steps 2 and 3 are what make the event mean anything. The bus has no
    durability: an unarmed subscriber at emit time does not get the event late,
    it never gets it at all — and nothing anywhere would say why the wizard did
    not run. Never reorder these.

    It is tempting to also await ``capabilities.ensure_discovered()`` here, so a
    wizard step that hands work to an agent finds its harness resolved. DON'T —
    it was tried and it wedges this signal. A sweep runs ``registry.test()`` per
    capability, which spawns real CLI probes (including a PTY running the claude
    binary), so the wait is unbounded in practice: measured at over three minutes
    on a developer machine, and on one where a probe hangs the event never fires
    at all. It is also unnecessary: ``resolve_default_worker_type`` is a
    SELECTION lookup over the seeded ``reference_kind``, not an availability
    probe, and ``Capability.ensure_seeded()`` has already run synchronously
    above. A harness that is genuinely absent is then reported by the step, which
    is where that failure belongs.

    Detached and non-raising: the app is already serving by the time this runs,
    and no failure here may change that.
    """
    log = logging.getLogger(__name__)
    try:
        from flow_sdk._version import __version__
        from flow_sdk.instance_settings import get_instance_settings
        from flow_sdk.server.builtin_triggers import reap_stale_trigger_rows, reconcile_wizard_triggers
        from flow_sdk.server.routes.bootstrap import first_bootstrap_served, system_content_ready
        from flow_sdk.tags import target_of
        from flow_sdk.tags.bus import make_tag_event, publish_tag
        from flow_sdk.utils.machine_id import local_entity_id

        await first_bootstrap_served.wait()

        if _system_content_index_task is not None:
            import asyncio as _asyncio

            await _asyncio.gather(_system_content_index_task, return_exceptions=True)

        await reconcile_wizard_triggers()
        await reap_stale_trigger_rows()
        system_content_ready.set()
        # A key crosses threads about eight times on its way to the PTY and back, and each crossing
        # waits for the interpreter's switch interval whenever another thread is computing (a tree
        # walk, the minute's upkeep). At the default 5 ms that was 46 ms at p99; at 0.5 ms, 21 ms.
        sys.setswitchinterval(0.0005)
        # Each dataset in a data source hears from its source now, not at that source's next poll --
        # beside the ready signal, never ahead of it.
        import asyncio as _asyncio_hosted

        from flow_sdk.datasets.stores import refresh_all_hosted  # noqa: PLC0415

        _HOSTED_REFRESH.add(task := _asyncio_hosted.create_task(refresh_all_hosted(), name="hosted-datasets-refresh"))
        task.add_done_callback(_HOSTED_REFRESH.discard)

        # make+publish rather than emit: `emit` returns None when nothing is
        # subscribed, and this line wants a stable event id in the log either
        # way — it is the join key the trigger log records as `cause_event_id`.
        event = publish_tag(
            make_tag_event(
                "app.ready",
                target_of("compute_node", local_entity_id("compute_node")),
                {
                    "version": __version__,
                    "instance": get_instance_settings().instance_name,
                },
            )
        )
        log.info("[app.ready] emitted event_id=%s", event.id)
    except Exception:
        log.exception("App-ready signal failed")


#: The detached system-content index task. Held so the app-ready signal can
#: AWAIT it — a wizard shipped in a system project is only discovered by that
#: walk, and its trigger is only armed once the row exists.
_system_content_index_task = None


async def _start_system_content_index() -> None:
    """Spawn the once-per-process system content index (system projects,
    markdown docs, assistant assets) as a detached background task. This
    used to run inline in the bootstrap request path — see
    ``bootstrap.index_system_content`` for why it must not."""
    try:
        import asyncio as _asyncio

        from flow_sdk.fs_store.indexer.auto_index import own_index_task
        from flow_sdk.server.routes.bootstrap import index_system_content

        global _system_content_index_task
        # Owned like an auto-index: a factory reset arriving while this pass is
        # still walking must cancel it, not let it write through the wipe.
        _system_content_index_task = own_index_task(
            _asyncio.create_task(index_system_content(), name="system-content-index")
        )
        print("  System content index: scheduled (background)")
    except Exception:
        logging.getLogger(__name__).exception("System content index: failed to start")


async def _prune_orphan_scheduler_jobs() -> None:
    """Drop persisted APScheduler jobs that no longer map to a live trigger.

    Runs after `_seed_service_triggers()` so the current builtin/user triggers
    are registered first; everything left in the jobstore without a matching
    entity is a stale orphan (see ``prune_orphan_scheduler_jobs``)."""
    try:
        from flow_sdk.server.scheduler import prune_orphan_scheduler_jobs

        pruned = await prune_orphan_scheduler_jobs()
        print(f"  Scheduler jobstore: pruned {pruned} orphan job(s)")
    except Exception:
        logging.getLogger(__name__).exception("Scheduler jobstore: orphan prune failed")


#: Entity types renamed (0.2.170: data_driver, secret_pack; 0.2.178: secret_pack → credential, its folders
#: moved by the 0.2.178 migration; later: stream_inbox_manager): their folders re-index (or the singleton
#: self-heals) under the new type, so a row still carrying the old string is dead weight no index sweep reaches.
RETIRED_TYPES = ("data_source_spec", "credential_spec", "secret_pack", "inbox_manager", "data_source_cursor")


async def _run_boot_lifts() -> None:
    """Every boot migration, in order, while nothing else of this process runs."""
    # The saved session status moves to its new words before anything reads it.
    await _boot_lift("migration_2026_12_session_status", "Session status")
    await _lift_this_computer_placement()
    await _boot_lift("migration_2026_11_project_deployments", "Project deployments")
    await _boot_lift("migration_2026_11_attachment_count", "Conversation attachment counts")
    await _boot_lift("migration_2026_11_draft_status", "Draft message status")
    await _boot_lift("migration_2026_11_offset_recency", "Conversation recency")
    await _boot_lift("migration_2026_11_context_relationships", "Context relationships")
    await _boot_lift("migration_2026_12_conversations_identity", "Conversations identity")
    await _boot_lift("migration_2026_12_agent_phone_identity", "Agent phone identity")
    await _boot_lift("migration_2026_12_statement_docs", "Statement docs")
    await _boot_lift("migration_2026_12_join_contacts", "Joined contacts")
    await _lift_credential_stores()
    await _lift_place_settings()
    await _lift_credential_guides()


async def _boot_lift(module: str, label: str) -> None:
    """Run a boot migration's ``lift`` before anything that reads what it moves; log its report when it
    did something. A failure is logged, never raised: boot goes on."""
    import importlib

    try:
        report = await importlib.import_module(f"flow_sdk.migrations.{module}").lift(dry_run=False)
        if any(getattr(report, name, None) for name in ("stripped", "moved", "failed")):
            for line in report.lines():
                logging.getLogger(__name__).info("%s", line)
    except Exception:
        logging.getLogger(__name__).exception("%s: lift failed", label)


async def _lift_this_computer_placement() -> None:
    """Deployments lost ``kind``/``slot``: this computer becomes the local node's placement, extra agent
    slots go — before anything reads this computer (``migration_2026_09_this_computer_placement``)."""
    await _boot_lift("migration_2026_09_this_computer_placement", "This computer placement")


async def _lift_credential_stores() -> None:
    """Where credential values live moves off pre-0.2.178 ``credential.json`` files onto deployments —
    before anything that reads a credential starts (``migration_2026_09_credential_stores``)."""
    await _boot_lift("migration_2026_09_credential_stores", "Credential stores")


async def _lift_place_settings() -> None:
    """A data source's per-machine settings move out of ``data_source.json`` into its credential — before
    any source reads them (``migration_2026_09_place_settings``)."""
    await _boot_lift("migration_2026_09_place_settings", "Place settings")


async def _lift_credential_guides() -> None:
    """An authored credential's inline guide moves into ``setup.md`` beside it
    (``migration_2026_09_credential_setup_md``)."""
    await _boot_lift("migration_2026_09_credential_setup_md", "Credential guides")


async def _prune_retired_type_rows() -> None:
    try:
        from flow_sdk.db import get_db_driver
        from flow_sdk.db.drivers.query import QueryFilter
        from flow_sdk.fs_store.orphan_removal import remove_orphan_row

        for type_name in RETIRED_TYPES:
            for record in await get_db_driver().get_all(QueryFilter(type=type_name)):
                await remove_orphan_row(str(record.id), type_name)
    except Exception:
        logging.getLogger(__name__).exception("Retired entity types: prune failed")


#: The one supervisor of the agent deployments running on this machine (``builtin/agent_serve``).
_AGENT_SERVER = None


async def _start_agent_server() -> None:
    """Every running local agent deployment's process runs (and its ``chat`` channel exists)."""
    global _AGENT_SERVER
    try:
        from flow_sdk.builtin.agent_serve import AgentServer
        from flow_sdk.config import default_service_config

        if _AGENT_SERVER is not None:
            # A second startup in one process (a test app, a reload) must not leave the first
            # supervisor's watch loop polling the database forever.
            await _AGENT_SERVER.stop()
        _AGENT_SERVER = AgentServer(
            run_processes=default_service_config.agent_run_deployments,
            watch_seconds=default_service_config.agent_watch_seconds,
        )
        await _AGENT_SERVER.start()
    except Exception:
        logging.getLogger(__name__).exception("Agent server: start failed")


def _start_event_runtimes() -> None:
    """What acts on an event nothing repeats: armed before the first request can cause one."""
    try:
        # The task ledger's runtime: dispatch subagent runs, deliver task news, feed the Tasks channel.
        from flow_sdk.tasks import runtime as task_runtime

        # The sources fed by the bus follow after the bind (``_start_bus_sources``).
        task_runtime.start(sources=False)
    except Exception:
        logging.getLogger(__name__).exception("Task runtime: start failed")
    try:
        # The app a conversation needs, on its row, and which one that is here.
        from flow_sdk.builtin import required_app

        required_app.start()
    except Exception:
        logging.getLogger(__name__).exception("Required app: start failed")
    try:
        # Invitations reach the local person's calendar as conversation messages.
        from flow_sdk.stream_inbox import event_invites

        event_invites.start()
    except Exception:
        logging.getLogger(__name__).exception("Event invitations: start failed")


async def _ensure_own_channels() -> None:
    """The local person's Tasks channel (their tasks as threads in their stream inbox) and own calendar."""
    try:
        from flow_sdk.tasks.cos import ensure_user_tasks_channel

        await ensure_user_tasks_channel()
    except Exception:
        logging.getLogger(__name__).exception("Tasks channel: ensure failed")
    try:
        from flow_sdk.stream_inbox.event_invites import ensure_user_calendar

        await ensure_user_calendar()
    except Exception:
        logging.getLogger(__name__).exception("Own calendar: ensure failed")


async def _prune_web_delivery_rows() -> None:
    """A ``micro_app`` row is a webapp definition now; the old DB-only delivery rows go — and so do the
    per-app endpoint rows from before a placement's ``admin`` / ``app`` proxies."""
    try:
        from flow_sdk.builtin.webapp_placement import prune_delivery_rows

        pruned = await prune_delivery_rows()
        if pruned:
            print(f"  Web apps: dropped {pruned} delivery row(s) — builds are served by their endpoints")
        from flow_sdk.builtin.webapp_placement import prune_per_app_endpoints

        folded = await prune_per_app_endpoints()
        if folded:
            print(f"  Web apps: dropped {folded} per-app endpoint row(s) — apps are routes of their audience proxy")
    except Exception:
        logging.getLogger(__name__).exception("Web apps: pruning delivery rows failed")


async def _prune_fileless_data_sources() -> None:
    """A configured data source is an asset now; rows with no ``data_source.json`` go, with their records."""
    try:
        from flow_sdk.builtin.data_source_sweeps import prune_fileless_data_sources

        pruned = await prune_fileless_data_sources()
        if pruned:
            print(f"  Data sources: removed {pruned} source(s) with no data_source.json")
    except Exception:
        logging.getLogger(__name__).exception("Data sources: file-less prune failed")


async def _migrate_list_configs() -> None:
    """One source reads one stream: a stored config listing N containers becomes N sources."""
    try:
        from flow_sdk.builtin.data_source_sweeps import migrate_list_configs

        split = await migrate_list_configs()
        if split:
            print(f"  Data sources: split {split} list config(s) into one source per entry")
    except Exception:
        logging.getLogger(__name__).exception("Data sources: list-config split failed")


async def _seed_service_triggers() -> None:
    """Upsert built-in system triggers (toplog filter watcher, etc.). Must run
    before `_start_fsop_watcher()` so the watcher's startup walk finds them."""
    try:
        from flow_sdk.server.builtin_triggers import seed_service_entities

        await seed_service_entities()
        print("  System triggers: upserted")
    except Exception:
        logging.getLogger(__name__).exception("System triggers: failed to seed")


async def _start_pty_parked_reaper() -> None:
    """Start the PtyRegistry sweep that drops parked connection ids.

    Every page reload parks its (per-page-load) connection id on each shell it
    watched, and nothing but this loop removes an id that never reconnects.
    Started with no TTL on purpose: the loop reaps parked ids only and never
    closes a PTY (the orphan close is a separate, untaken product decision).
    """
    try:
        from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry

        await pty_registry.start_cleanup_task()
        print("  PTY parked-id reaper: started (background, periodic)")
    except Exception as _e:  # noqa: BLE001
        print(f"  PTY parked-id reaper: failed to start ({_e})")


async def _start_fsop_watcher() -> None:
    """Start the FSOp watcher: catch up, then spawn one awatch task per trigger."""
    try:
        from flow_sdk.server.fsop_watcher import fsop_watcher

        await fsop_watcher.start()
        # Arm TAG triggers (unified-bus subscriptions — flow-events phase 4).
        from flow_sdk.builtin.tag_triggers import start_tag_triggers

        await start_tag_triggers()
        from flow_sdk.stream_inbox import filing_trigger
        from flow_sdk.stream_inbox.message_tags import reconcile as reconcile_message_processing

        filing_trigger.start()   # first: an automation the restart picks up waits for its message's project
        await reconcile_message_processing()
        # Arm graph-level flow subscriptions (flow-events phase 5).
        from flow_sdk.graph_workflow_manager import get_graph_workflow_manager

        await get_graph_workflow_manager().arm_all_flow_subscriptions()
        # Arm every stream inbox lane (ingested cloud records → conversations, and mail
        # to an agent's own mailbox → that agent). Backend subscribers rather
        # than GraphWorkflows on purpose: it must not be possible to break your
        # stream inbox by editing a graph. `start_stream_inbox` owns the order they depend on.
        from flow_sdk.stream_inbox import start_stream_inbox

        start_stream_inbox()
        # Arm the data-source change lane. Any producer — a webhook relay, a
        # CLI, a scheduler — announces a change with the same envelope, and this
        # is what makes the bus the way in rather than each producer needing a
        # private path to the ingest subsystem.
        from flow_sdk.ingest.change_event import subscribe as subscribe_source_changes

        subscribe_source_changes()
        # A change to what a project's setup status reads marks it stale (``core/project_status``).
        from flow_sdk.core.project_status.hooks import subscribe as subscribe_project_status

        subscribe_project_status()
        print(f"  FSOp watcher: started ({len(fsop_watcher)} trigger(s))")
    except Exception:
        logging.getLogger(__name__).exception("FSOp watcher: failed to start")


async def _start_transcript_streamer() -> None:
    """Attach the cursor store, then start the idle sweeper and the fast scan of live sessions.

    The full scan of every transcript is the heartbeat's (``transcript_streamer.catch_up``): its
    first run, after the first bootstrap, also closes the "modified while server was down" gap.
    """
    try:
        import asyncio as _asyncio

        from flow_sdk.builtin.agentic_process import transcript_scan
        from flow_sdk.instance_settings import get_instance_settings
        from flow_sdk.transcript_streamer import transcript_streamer_registry

        # Persisted cursors: a scan skips every file already consumed, in this run or a prior one.
        await _asyncio.to_thread(
            transcript_streamer_registry.configure_cursors,
            get_instance_settings().transcript_cursors_path,
        )
        await transcript_streamer_registry.start_idle_sweeper()
        transcript_scan.start()
        from flow_sdk.builtin.agentic_process import recap_trigger

        await recap_trigger.start()
        print("  Transcript streamer: started")
    except Exception:
        logging.getLogger(__name__).exception("Transcript streamer: failed to start")


async def _start_notification_scanner() -> None:
    """Scan for incoming notifications on startup."""
    try:
        import asyncio as _asyncio

        from flow_sdk.app.actions.notification_scanner import scan_incoming_notifications
        from flow_sdk.builtin.user import User as _User

        local_user = await _User.get_one({"uname": "local"})
        if local_user:
            _asyncio.create_task(scan_incoming_notifications(local_user.id))
    except Exception as e:
        print(f"  Notification scanner: failed to start ({e})")


async def _start_stream_inbox_catchup() -> None:
    """Pull any FlowMessages that landed on the hub while the app was offline.

    Startup is only ONE of the two catch-up transitions — logging in is the
    other, and it runs the same sweep from ``cloud_login._finalize_login``
    (this one bails on ``hub_auth_available()`` when the app boots logged out).
    See ``flow_sdk.stream_inbox.catchup`` for why the sweep exists at all.
    """
    import asyncio

    async def _run():
        from flow_sdk.server.routes.bootstrap import ensure_secret_recovery
        from flow_sdk.stream_inbox.catchup import start_hub_catchup

        await ensure_secret_recovery()
        start_hub_catchup("startup")
        # Prompts already delivered and approved whose turn never ran (or died
        # mid-run) — the catch-up cannot see those, they are already local.
        from flow_sdk.app.actions.execute_prompt import recover_interrupted_sessions

        try:
            await recover_interrupted_sessions()
        except Exception as e:  # noqa: BLE001 — never block startup
            logging.warning("[session] startup recovery sweep failed: %s", e)

    asyncio.create_task(_run(), name="stream-inbox-catchup-startup")


async def _start_cloud_ws_listener() -> None:
    """Start the outbound authenticated hub WebSocket listener when logged in."""
    import asyncio as _asyncio

    async def _run() -> None:
        try:
            from flow_sdk.cloud_client.hub_bridge import hub_ws_bridge
            from flow_sdk.cloud_client.ws_client import hub_ws_manager
            from flow_sdk.server.routes.bootstrap import ensure_secret_recovery

            await ensure_secret_recovery()

            # Install the bridge before starting the manager so the inbound
            # dispatcher is ready to consume frames the moment the WS connects.
            hub_ws_bridge.install()
            await hub_ws_manager.start(wait_connected=True)
            # The hub's own answer to "who am I" is what makes this box signed in to FlowPad
            # (``core.status.hub_status``): a stored credential is only a claim until the hub
            # names the same user. Asked once here, at boot, rather than on a UI's request.
            if hub_ws_manager.is_connected:
                await hub_ws_manager.verify_current_user()
        except Exception as e:
            logging.getLogger(__name__).info("Cloud WS listener: failed to start (%s)", e)

    _asyncio.create_task(_run(), name="cloud-ws-listener-startup")


async def _start_remote_control_worker() -> None:
    """Serve this machine's Remote control node to the hub (``server/remote_control_worker``), when it has one."""
    try:
        from flow_sdk.server import remote_control_worker

        remote_control_worker.start_if_needed()
    except Exception as e:  # noqa: BLE001 — never block startup
        logging.getLogger(__name__).info("Remote control worker: failed to start (%s)", e)


async def _shutdown_extras():
    """Clean up server.json and stop cron scheduler."""
    import asyncio as _asyncio

    from flow_sdk.config import clear_server_info
    from flow_sdk.server import audience_listener, webhook_listener

    await _stop_after_bind()
    await _asyncio.gather(webhook_listener.stop(), audience_listener.stop())

    try:
        from flow_sdk.server import remote_control_worker

        await remote_control_worker.stop()
    except Exception:
        logging.getLogger(__name__).debug("Remote control worker: stop failed", exc_info=True)

    if _AGENT_SERVER is not None:
        try:
            await _AGENT_SERVER.stop()
        except Exception:
            logging.getLogger(__name__).debug("Agent server: stop failed", exc_info=True)

    # Symmetric with the start above: the runtime subscribes to `task.*` on the
    # process-wide bus, so a shutdown that leaves it subscribed leaves a live
    # dispatcher behind — it kept claiming tasks created after the server it
    # belonged to was gone.
    try:
        from flow_sdk.tasks import runtime as task_runtime

        task_runtime.stop()
    except Exception:
        logging.getLogger(__name__).debug("Task runtime: stop failed", exc_info=True)

    try:
        from flow_sdk.builtin.agentic_process.process_hooks import clear_process_hook_callbacks

        clear_process_hook_callbacks()
    except Exception:
        pass

    # Close the process-shared outbound hub HTTP client (kept alive across calls
    # so its TLS context isn't rebuilt per request — see hub_http._hub_client).
    try:
        from flow_sdk.cloud_client.transport.hub_http import close_hub_client

        await close_hub_client()
    except Exception:
        pass

    # Stop cron scheduler
    try:
        from flow_sdk.server.scheduler import stop_scheduler

        stop_scheduler()
    except Exception:
        pass

    try:
        from flow_sdk.cloud_client.ws_client import hub_ws_manager

        await hub_ws_manager.stop()
    except Exception:
        pass

    # Stop FSOp watcher — cancel all per-trigger awatch tasks
    try:
        from flow_sdk.server.fsop_watcher import fsop_watcher

        await fsop_watcher.stop()
    except Exception:
        pass

    # Stop the PtyRegistry parked-id reaper loop
    try:
        from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry

        await pty_registry.stop_cleanup_task()
    except Exception:
        pass

    # Stop the transcript scans and the idle sweeper. A full scan still running is cancelled, and
    # its child process with it, so it cannot outlive the server parsing transcripts for nobody.
    try:
        from flow_sdk.transcript_streamer import transcript_streamer_registry

        await transcript_streamer_registry.stop_idle_sweeper()
        from flow_sdk.builtin.agentic_process import transcript_scan
        from flow_sdk.transcript_streamer.catch_up import stop_full_scan

        await transcript_scan.stop()
        await stop_full_scan()
        from flow_sdk.builtin.agentic_process import recap_trigger

        await recap_trigger.stop()
        from flow_sdk.stream_inbox import filing_trigger

        await filing_trigger.stop()
        await transcript_streamer_registry.flush_cursors()
    except Exception:
        pass

    print("Shutting down minihub server...")
    create_time = None
    try:
        create_time = psutil.Process(os.getpid()).create_time()
    except Exception:
        pass
    clear_server_info(
        expected_pid=os.getpid(),
        expected_create_time=create_time,
        expected_generation=os.environ.get("FLOWPAD_SERVICE_GENERATION"),
    )
    print("Shutdown complete.")


server = FlowServer()
server.add_router(auth_router)
server.add_router(cloud_router)
server.add_router(privacy_router)
server.add_router(browser_profiles_router)
server.add_router(hooks_router)
server.add_router(directory_router)
server.add_router(detection_router)
server.add_router(search_router)
server.add_router(testing_router)
server.add_router(ui_router)
server.add_router(watch_router)
server.add_router(websocket_router)
# Ahead of the graph catch-all (added by FlowServer after every app router): the
# endpoint proxy needs the raw body and a WebSocket route, which the graph has neither of.
from .routes.service_endpoint import router as service_endpoint_router  # noqa: E402

server.add_router(service_endpoint_router)
server.add_router(webhook_api_router)
server.add_router(data_source_webhook_router)
from flow_sdk.server.routes.tasks import router as task_ledger_router  # noqa: E402

server.add_router(task_ledger_router)
server.add_router(assets_router)
server.add_router(project_router, prefix="/api/v1")
server.add_router(debug_router)
server.add_router(ingest_router)
server.add_router(runs_router)
server.add_router(tags_router)
server.add_router(display_router)
server.add_router(snippet_router)
server.add_router(headless_turn_router)
server.add_router(shell_router)
server.add_router(asset_share_router)
server.add_router(subgraph_router)
server.add_router(ask_router)
server.add_router(navigate_router)
server.add_router(agent_records_router)
server.add_router(transcripts_router)
server.add_router(dep_graph_router)
server.add_router(version_router)
server.add_router(favorites_router)
server.add_router(markdown_index_router, prefix="/api/v1")
server.add_router(pty_stream_router, prefix="/api/v1")
server.add_router(activity_router)
server.add_router(docs_graph_router)
server.add_router(semantic_checker_router)
server.add_router(capabilities_router)
server.add_router(kinds_router)
server.add_router(cards_router)
server.add_router(toplog_router)
server.add_router(graph_workflows_router)
server.add_router(agents_router)
server.add_router(journeys_router)
server.add_router(network_errors_router)
server.add_router(git_router)
server.add_router(worldview_router)
from flow_sdk.server.routes.it_session import router as it_session_router  # noqa: E402

server.add_router(it_session_router)
from flow_sdk.server.routes.remote_control import router as remote_control_router  # noqa: E402

server.add_router(remote_control_router)

server.on_startup(_on_server_startup)
server.on_shutdown(_shutdown_extras)

app = server.create()


# ── Mount UI assets (before graph catch-all already handled by FlowServer) ───
# Priority: ui/dist/assets (Vite build) > static/assets, from the same root as index.html
from .routes.ui import _get_index_candidates, _repo_root_for_ui, serve_index_html  # noqa: E402


def _get_assets_path() -> Path | None:
    """Find the assets directory, handling both dev and PyInstaller modes."""
    if getattr(sys, "frozen", False):
        # PyInstaller bundle — assets are in _MEIPASS/server/static/assets
        return Path(sys._MEIPASS) / "server" / "static" / "assets"
    else:
        server_dir = Path(__file__).parent
        repo_root = _repo_root_for_ui(server_dir)
        candidates = [
            repo_root / "ui" / "dist" / "assets",
            server_dir / "static" / "assets",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
    return None


class _BuiltAssets(StaticFiles):
    """The built UI's files, each sent in one piece. In Starlette's 64 KB pieces every one waits its turn on the
    loop and a worker thread, among the calls the opening page makes: 86 turns for the document editor's file."""

    PIECE_BYTES = 16 * 1024 * 1024

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        if isinstance(response, FileResponse):
            response.chunk_size = self.PIECE_BYTES
        return response


_assets_path = _get_assets_path()
if _assets_path and _assets_path.exists():
    app.mount("/assets", _BuiltAssets(directory=str(_assets_path)), name="assets")


# ── Type icons (/icons/<file>) ───────────────────────────────────────────────
# ``TypeInfo.icon`` may name a lucide glyph OR a file this backend serves; the
# frontend absolutises the second against THIS origin (ts_sdk ``iconAssetUrl``).
# Backend origin, not the frontend's, because the file is declared by the type
# registry — a plugin's bespoke glyph is something only this server knows about
# and only this server can hand out.
#
# Its own directory rather than ``server/static/`` (see that directory's
# README): a dev backend has no built ``static/`` at all, and packaging wipes it
# wholesale, so a checked-in icon would not survive either.
def _get_type_icons_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "server" / "icons"
    return Path(__file__).parent / "icons"


_type_icons_path = _get_type_icons_path()
if _type_icons_path.exists():
    app.mount("/icons", StaticFiles(directory=str(_type_icons_path)), name="type-icons")


# ── Icon pack assets (/icon-packs/<kind>/<file>) ─────────────────────────────
# An ``icon_pack`` asset lives in whatever scope holds it, so no static mount can
# name its directory: the registry knows which folder serves each kind, and only
# files inside that folder are served. A pack that failed validation or collides
# with another has no folder here, and only files a validated icon names are
# handed out -- never a rejected SVG that happens to sit in the folder.
@app.get("/icon-packs/{kind}/{asset_path:path}", include_in_schema=False)
async def icon_pack_file(kind: str, asset_path: str):
    from fastapi import HTTPException  # noqa: PLC0415
    from fastapi.responses import FileResponse  # noqa: PLC0415

    from flow_sdk.icons import icons  # noqa: PLC0415

    target = icons.served_file(kind, asset_path)
    if target is None:
        await icons.sync_indexed()
        target = icons.served_file(kind, asset_path)
    if target is None:
        raise HTTPException(status_code=404, detail="icon not found")
    return FileResponse(target, media_type="image/svg+xml", headers={"Content-Security-Policy": "script-src 'none'"})


# ── Root-level public files ──────────────────────────────────────────────────
# Files in ``ui/public/`` end up at the root of the built ``dist/`` (and thus
# at the root of ``flow_sdk/server/static/``). These are referenced from places
# the JS bundle can't fingerprint — ``index.html`` itself (favicon, og:image)
# and the ``ws-test.html`` dev page. JSX-imported icons live in
# ``ui/src/assets/`` instead and are served via the hashed ``/assets/`` mount.
#
# Explicit list (no broad ``mount("/", ...)``) keeps the public surface
# auditable: adding a new file requires editing this set.
_PUBLIC_ROOT_FILES: tuple[str, ...] = ("favicon.ico", "logo.png", "ws-test.html")


def _serve_public_file(name: str):
    """Build a GET handler that returns ``static_root / name`` or 404."""
    static_root = _assets_path.parent if _assets_path else None

    async def _handler():
        from fastapi.responses import FileResponse, HTMLResponse

        if static_root is None:
            return HTMLResponse(content="not found", status_code=404)
        candidate = static_root / name
        if not candidate.exists():
            return HTMLResponse(content="not found", status_code=404)
        return FileResponse(candidate)

    return _handler


if _assets_path and _assets_path.exists():
    for _public_name in _PUBLIC_ROOT_FILES:
        app.add_api_route(
            f"/{_public_name}",
            _serve_public_file(_public_name),
            methods=["GET"],
            include_in_schema=False,
        )


# ── Mount SDK static files (/sdk/flowpad-sdk.js) ─────────────────────────────
def _get_sdk_path() -> Path | None:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "minihub" / "static" / "sdk"
    else:
        return Path(__file__).parent / "static" / "sdk"


import flow_sdk.builtin.faas.serve_static  # noqa: E402, F401 -- registers .js/.mjs as JavaScript for /sdk too


class _RevalidatedStaticFiles(StaticFiles):
    """Static files that are always revalidated (ETag/304), never heuristically cached.

    ``/sdk/flowpad-sdk.js`` is a FIXED name whose body changes on every SDK
    build (it imports a hashed chunk). Without a Cache-Control header the
    browser caches it heuristically and a served app keeps importing the
    PREVIOUS build's chunk long after a rebuild — observed as an iframe app
    running an SDK that predates a just-added entity class.
    """

    def file_response(self, *args, **kwargs):  # type: ignore[override]
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


_sdk_path = _get_sdk_path()
if _sdk_path and _sdk_path.exists():
    app.mount("/sdk", _RevalidatedStaticFiles(directory=str(_sdk_path)), name="sdk")

# ── SPA fallback ─────────────────────────────────────────────────────────────
from fastapi import Request as _Request
from fastapi.responses import HTMLResponse as _HTMLResponse


@app.get("/{full_path:path}")
async def _spa_fallback(request: _Request, full_path: str):
    # Don't intercept API, health, or asset routes
    if full_path.startswith(("api/", "health/", "assets/", "sdk/", "ping", "prompt")):
        return _HTMLResponse(content="Not found", status_code=404)
    for candidate in _get_index_candidates():
        if candidate.exists():
            # Inject the runtime API origin so deep links (e.g. /dock/shell/…)
            # hit the serving backend, not the bundle's baked URL.
            # encoding= on purpose: the shell is UTF-8, the host codepage is not.
            return serve_index_html(candidate.read_text(encoding="utf-8"), request)
    return _HTMLResponse(content="UI not found", status_code=404)


_startup_times["after_app_init"] = time.time()


def _print_startup_timing():
    """Print detailed startup timing information."""
    if not _startup_times:
        return

    print("\n" + "=" * 60)
    print("SERVER STARTUP TIMING REPORT")
    print("=" * 60)

    start = _startup_times.get("module_import_start", 0)

    # Phase timings
    phases = [
        ("build_and_init", "before_build", "after_app_init"),
    ]

    total_measured = 0
    for phase_name, before_key, after_key in phases:
        if before_key in _startup_times and after_key in _startup_times:
            elapsed = _startup_times[after_key] - _startup_times[before_key]
            total_measured += elapsed
            print(f"  {phase_name:<20} {elapsed * 1000:7.2f} ms")

    module_to_app = _startup_times["after_app_init"] - start
    print("-" * 60)
    print(f"  {'Total (import->ready)':<20} {module_to_app * 1000:7.2f} ms")
    print("=" * 60 + "\n")


def start_server(port: int):
    """
    Start the FastAPI server in the current thread.

    Args:
        port: Port number to listen on
    """
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def wait_for_login_callback(timeout_sec: int = None):
    """
    Wait for the login_callback endpoint to be called.
    Runs the server in a separate thread and waits for login.

    Args:
        timeout_sec: Timeout in seconds (if None, uses config default)

    Returns:
        dict: Login result if received, or timeout error
    """
    # Reset state
    state.login_result = None
    state.login_received.clear()

    # Get config values
    setup_defaults()

    # Get timeout from config if not provided
    if timeout_sec is None:
        timeout_str = get_config_value("login_callback_timeout")
        timeout_sec = int(timeout_str) if timeout_str else 30

    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    port = get_instance_settings().port

    # Start server in daemon thread
    server_thread = threading.Thread(target=start_server, args=(port,), daemon=True)
    server_thread.start()

    # Give server time to start
    time.sleep(1)

    print(f"Local server started on http://127.0.0.1:{port}")
    print(f"Waiting for login (timeout: {timeout_sec}s)...")

    # Wait for login with timeout
    if state.login_received.wait(timeout=timeout_sec):
        return state.login_result
    else:
        return {"success": False, "error": "Timeout", "message": f"No login received within {timeout_sec} seconds"}


if __name__ == "__main__":
    setup_defaults()
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    port = get_instance_settings().port
    print(f"Starting minihub server on http://127.0.0.1:{port}")
    start_server(port)
