"""The shared scaffold for one headless (print-mode) turn.

Every vendor driver's ``headless_prompt`` ends the same way: register the worker,
schedule a task that drains it into the process, and make absolutely sure the
prompt slot is released on every exit path. That tail was copied four times.

**Why this is a function and not a base class.** ``WorkerDriver`` is a
*structural* Protocol, and two contract tests assert on the ABSENCE of
attributes — ``test_cli_driver_contract.py`` checks
``not hasattr(CodexDriver, "report_event")`` and
``not hasattr(OpenCodeDriver, "preassign_interactive_session_id")``. A base class
would grant those attributes to every driver and break both. A free function
grants nothing.

**Where the seam is.** This helper begins at ``register_prompt_worker``.
Everything before it — building the ``AgenticContext``, resolving env and
secrets, the resume gate, model overrides, config generation, and any
preassigned session id — stays in the vendor's own prologue, because that work
genuinely differs per vendor. Keeping the seam here also means
``apply_worker_secret_env`` is still imported into each driver's namespace,
which ``test_agentic_process_turn_cleanup.py`` monkeypatches by module.

**The invariant this exists to protect.** Between ``register_prompt_worker`` and
``asyncio.create_task``, THIS frame owns the worker slot: the caller's admission
``finally`` can no longer clean it, because registration popped the admission and
moved ownership into ``_PROMPT_WORKERS``. A raise in that window leaks the slot
and pins ``prompt_worker_active`` True forever — a permanent 409 plus a stuck
busy flag. Four copies of that protocol meant four places to get it wrong.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from typing import TYPE_CHECKING, Awaitable, Callable

from flow_sdk.builtin.agentic_process import worker_identity
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    AgenticContext,
    AgenticWorker,
    WorkerSpawnError,
    clear_spawn_latch,
    latch_spawn_failure,
    latch_turn_failure,
)
from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import error_frame
from flow_sdk.builtin.agentic_process.worker_turns import WorkerTurns
from flow_sdk.responses.response import ApiSuccessResponse

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerDriver
    from flow_sdk.responses.response import ApiResponse


async def run_headless_turn(
    driver: "WorkerDriver",
    process: "AgenticProcess",
    worker: AgenticWorker,
    *,
    prompt: str,
    context: AgenticContext,
    logger: logging.Logger,
    save_running_status: bool = True,
    emit_failure_level: int = logging.DEBUG,
    on_turn_finally: Callable[[], Awaitable[None]] | None = None,
    setup_error: WorkerSpawnError | None = None,
) -> "ApiResponse":
    """Register ``worker``, schedule its turn, and guarantee slot release.

    ``driver`` supplies the three strings that used to be passed separately and
    were mechanically derivable from it all along: the log prefix
    (``<ClassName>.headless_prompt``), the asyncio task name
    (``<driver.name>-<short id>``, so a hung turn is attributable), and the
    worker name in the response. Taking the driver rather than inheriting from a
    base class is deliberate — see the module docstring.

    ``logger`` stays explicit rather than being derived from ``driver``: it is
    the CALLING DRIVER's logger, not this module's. Passing it keeps every
    record under ``…cli_drivers.<vendor>.driver``; taking this module's would
    silently move them all and break per-vendor log filters and ``caplog``
    assertions.

    ``save_running_status`` — flip the process to RUNNING. Claude passes False
    because it saves *before* registering the worker, and that ordering is
    preserved by leaving the save in its prologue.

    ``emit_failure_level`` — claude logs a failed ``emit_flow_data`` at ERROR
    where the other three use DEBUG. Preserved rather than normalised because
    changing a production vendor's log level is a behaviour change, not a
    refactor; nothing here endorses the divergence.

    ``setup_error`` — the driver could not fund the turn (``apply_worker_secret_env`` refused:
    no usable LLM source). The turn still runs, as a failure: the chat hears why and the process
    ends FAILED with the start_failure latch, the same path a missing binary takes. Raised out of
    ``headless_prompt`` instead, it left the process untouched and the caller holding an exception.

    ``on_turn_finally`` — extra teardown, awaited BEFORE ``end_headless_turn``: when a
    turn ends while its process stays parked (``WorkerTurns.end``), and in the
    ``finally``, AFTER ``unregister_prompt_worker``. A turn that parked gets both, the
    second for what the CLI wrote since, so it must be safe to run again. Claude uses it
    to strip a materialised ``fork_session_id`` and to record the model that answered.
    """
    from flow_sdk.builtin.agentic_process.agentic_process import (  # noqa: PLC0415
        register_prompt_task,
        register_prompt_worker,
        unregister_prompt_worker,
    )

    log_prefix = f"{type(driver).__name__}.headless_prompt"
    await clear_spawn_latch(process)

    async def take_links() -> None:
        if hasattr(process, "take_stored_links"):  # a callback set during the turn survives the tail's saves
            await process.take_stored_links()

    async def tear_down_turn() -> None:
        if on_turn_finally is not None:
            try:
                await on_turn_finally()
            except Exception:  # any vendor's teardown: whatever it raises, the turn still has to end
                logger.debug("%s: turn teardown failed", log_prefix, exc_info=True)

    async def tear_down_parked_turn() -> None:
        await take_links()
        await tear_down_turn()

    register_prompt_worker(process.id, worker)
    # The turns this worker runs (see ``worker_turns``): one turn for a worker that exits
    # with its answer, several for one the agent left background work running in.
    turns = WorkerTurns(process, worker, log_prefix=log_prefix, on_turn_end=tear_down_parked_turn)
    turns.register()
    # See the module docstring: from here until create_task, this frame owns the
    # slot. Every exit path below must release it.
    try:
        # Create the tee up front so `tail_status` reports INITIALIZING rather
        # than nothing before the first event lands. Workers without a tee
        # (claude) answer None and fall through. Skip when setup already failed:
        # no worker will spawn, so an empty tee would look like a fresh transcript.
        if setup_error is None:
            try:
                transcript_path = worker.transcript_path
                if transcript_path is not None and not transcript_path.exists():
                    transcript_path.parent.mkdir(parents=True, exist_ok=True)
                    transcript_path.touch()
            except OSError:
                logger.debug("%s: transcript pre-touch failed", log_prefix, exc_info=True)

        if save_running_status:
            from flow_sdk.builtin.agentic_process.session_status import StatusEvent  # noqa: PLC0415

            if process.apply_status(StatusEvent.TURN_STARTED):
                try:
                    await process.save()
                except Exception:
                    logger.debug("%s: lifecycle save failed", log_prefix, exc_info=True)

        # Multi-turn correctness: see AgenticProcess._discover_status_from_transcript.
        # Flip the projection to RUNNING for the duration of this turn and
        # broadcast it now so the closing notify_updated (which carries the
        # JSONL-derived COMPLETE) is a real edge for SDK mirrors.
        object.__setattr__(process, "_turn_in_flight", True)
        turns.open = True
        try:
            await process.notify_updated()
        except Exception:
            logger.exception("%s: start-of-turn notify_updated failed", log_prefix)

        # Session adoption (and its restart-snapshot bookkeeping) is owned by
        # AgenticProcess.adopt_worker_session; the turn-scoped adopter trusts
        # only the turn-initial report (spurious-rotation guard).
        adopt_session = process.make_turn_session_adopter(log_prefix)

        async def _run_turn() -> None:
            try:
                if setup_error is not None:
                    try:
                        await process.emit_flow_data(error_frame(str(setup_error)).model_dump())
                    except Exception:
                        logger.log(emit_failure_level, "%s: emit_flow_data failed", log_prefix, exc_info=True)
                    raise setup_error
                # Who the worker is goes on the row the moment it spawns (worker_identity).
                worker.on_spawn = functools.partial(worker_identity.record, process)
                async for fd in worker.execute(prompt=prompt, context=context):
                    await adopt_session(worker.get_session_id())
                    fd = await turns.route(fd)
                    if fd is None:
                        continue
                    await latch_turn_failure(process, worker, fd)
                    try:
                        await process.emit_flow_data(fd.model_dump())
                    except Exception:
                        logger.log(
                            emit_failure_level,
                            "%s: emit_flow_data failed",
                            log_prefix,
                            exc_info=True,
                        )
            except WorkerSpawnError as e:
                # No subprocess ever started — end the process FAILED with the
                # start_failure latch (the ERROR frame was already emitted).
                await latch_spawn_failure(process, e)
            except Exception:
                logger.exception("%s: worker error", log_prefix)
            finally:
                from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

                await take_links()

                cleanup(process)
                unregister_prompt_worker(process.id, worker)
                await worker_identity.forget(process, worker)
                await tear_down_turn()
                # Terminal status broadcast + completion-driven queue advance
                # (see AgenticProcess.end_headless_turn).
                await turns.finish()

        task = asyncio.create_task(_run_turn(), name=f"{driver.name}-{process.id[:8]}")
        register_prompt_task(process.id, task, on_done=process.settle_ended_turn)
    except BaseException:
        from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

        cleanup(process)
        # _run_turn never took ownership of the slot — release it here so the
        # next turn is not permanently rejected with a 409.
        turns.discard()
        unregister_prompt_worker(process.id, worker)
        raise
    return ApiSuccessResponse(data={"status": "started", "worker": driver.name})
