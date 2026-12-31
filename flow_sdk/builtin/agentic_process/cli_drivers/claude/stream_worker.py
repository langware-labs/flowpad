"""ClaudeCLIStreamWorker — print-mode Claude Code with per-event streaming.

Spawns ``claude -p --output-format stream-json --verbose`` as a subprocess,
reads stdout line-by-line, parses each line once, and converts the event
into FlowData via ``claude_event_to_flowdata.convert_event``, yielding it to
the caller.

This worker is the one used by the ``AgenticProcess.prompt`` action for
chat surfaces that need live FlowData.

Session continuity:
- If ``context.resume_session_id`` is set, passes ``--resume <sid>``. Claude
  continues the existing JSONL.
- Otherwise lets Claude generate a fresh session id. The first ``system:init``
  event on the stream carries it; we capture it onto ``self._session_id`` so
  callers can persist it on the AgenticProcess for the next turn.

Prompt delivery / cancel semantics:
- The prompt is delivered as a ``stream-json`` user message on the child's
  stdin (``--input-format stream-json``), NOT as an argv positional. Keeping
  stdin open unlocks the CLI's own cancellation protocol: ``close_session()``
  first writes a ``control_request/interrupt`` frame — the CLI aborts the turn
  itself, records the interrupted tool calls in its session JSONL (so the
  session stays coherent and resumable) and emits a proper ``result`` event.
  Only if the CLI doesn't wind down within the existing ``CANCEL_GRACE_SECONDS``
  does the legacy SIGTERM → grace → SIGKILL escalation run.
- In streaming-input mode the CLI stays alive after the turn waiting for more
  stdin; ``execute()`` closes stdin once the CLI reports ``idle`` (its own
  ``session_state_changed``, enabled by ``CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS``)
  AND no background work is running, so the process exits and the stream reaches
  EOF. Closing at ``result`` instead exited a process whose background command
  was still running. While that work runs the worker is *parked* (``parked``):
  alive, idle, and able to take a new user message on the same stdin
  (``claim_for_message`` + ``write_user_message``) — see ``worker_turns``. A CLI
  that never reports its state is closed at ``result``.
- A job the CLI's own scheduler holds (``CronCreate``, a ``ScheduleWakeup``
  wakeup) keeps the worker parked the same way: it fires only while the process
  lives, and ``background_tasks_changed`` never lists it, so the worker tracks
  it from the tool calls (``_observe_cron_jobs``).
- The session title a first turn asks for is made beside the turn and dropped when
  stdin closes, so an answered turn's worker is parked until the CLI answers that
  request too (``parked_for_title``). The turn does not wait for it.
- A user-requested cancel is NOT an error: after ``close_session()``, the
  interrupted turn's ``result`` (which the CLI reports as ``is_error``) is
  reclassified to ``outcome=aborted`` and the worker emits the canonical
  turn-abort STATUS frame (``subtype=turn_aborted``, ``turn-terminated=true``)
  instead of ``exit-error``. Genuine crashes still surface ``exit-error``.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import os
import time
from typing import AsyncIterator
from uuid import uuid4

from flow_sdk import toplog
from flow_sdk.builtin.agentic_process.cli_drivers.claude.claude_cron_job import (
    SCHEDULE_TOOLS,
    ClaudeCronJob,
    content_blocks,
    cron_job_from_result,
    restored_cron_jobs,
)
from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions, fresh_instructions_flags
from flow_sdk.builtin.agentic_process.cli_drivers.claude.credential import (
    ensure_fresh_before_turn,
)
from flow_sdk.builtin.agentic_process.cli_drivers.claude.event_to_flowdata import (
    ClaudeSubagentTasks,
    convert_event,
    final_end_frame,
)
from flow_sdk.builtin.agentic_process.cli_drivers.claude.launch_screen import classify_auth
from flow_sdk.builtin.agentic_process.cli_drivers.claude.session_history import get_session_jsonl_path
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    STREAM_JSON_LINE_LIMIT_BYTES,
    AgenticContext,
    AgenticWorker,
    WorkerSpawnError,
    build_worker_spawn_env,
    resolve_worker_argv0,
    stamp_cli_run_id,
    terminate_asyncio_process_tree,
    wait_for_asyncio_process_or_kill_tree,
    worker_spawned,
)
from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import (
    error_frame,
    status_frame,
)
from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import AGENT_OWNER_ATTRIBUTE
from flow_sdk.builtin.agentic_process.cli_drivers.transcript_durability_gate import (
    TranscriptDurabilityGate,
    stream_event,
)
from flow_sdk.builtin.agentic_process.turn_abort import (
    TURN_TERMINATED_ATTR,
    abort_status_frame,
)
from flow_sdk.builtin.process_lifecycle import is_recoverable_worker_interruption
from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
    FlowData,
    FlowElementType,
)
from flow_sdk.instance_settings import get_instance_settings

logger = logging.getLogger(__name__)

# Grace period before escalating SIGTERM → SIGKILL. Keep under the UI's cancel
# timeout (~10 s) so a stuck subprocess never wedges the chat.
CANCEL_GRACE_SECONDS = 5.0


# What a user sees in place of the CLI's raw auth 401. The raw text is always
# logged first — see ``_humanize_auth_error``.
_AUTH_ERROR_TEXT = (
    "Couldn't verify this machine's Claude sign-in, so the message wasn't sent. "
    "This usually clears on its own — try sending it again. "
    "If it keeps happening, the machine needs to sign in to Claude again."
)


class _TranscriptDurabilityGate(TranscriptDurabilityGate):
    """The shared ordering gate, told what Claude's three vendor facts are.

    Claude Code 2.1.207 writes an ``assistant`` stream-json event to stdout
    before appending the matching assistant row to its session JSONL. Exposing
    that frame immediately lets a caller receive the reply and synchronously
    read a stale ``transcript/full`` snapshot.

    Claude Code 2.1.207 reports ``stop_reason=null`` even on its final text
    event. Its stable discriminator is the message content: intermediate tool
    events contain a ``tool_use`` block, while the terminal answer produces a
    CHAT frame without one. Explicit ``tool_use`` / ``pause_turn`` reasons are
    intermediate too; all other CHAT-producing assistant events are terminal
    CANDIDATES, including ``end_turn``, ``max_tokens``, error/refusal stops,
    and the real null-stop shape.

    Streaming-input mode (``--input-format stream-json``) splits one assistant
    message into PER-BLOCK events, so a tool call's narration text arrives as
    its own text-only assistant event — shape-identical to the final answer.
    A candidate is therefore held only until the stream proves the turn is
    continuing: a following ``assistant`` or ``user`` (tool_result) event
    means the held block was narration. Passive events
    (``rate_limit_event``-style statuses) are not continuations — they may
    legitimately trail the real final answer, so they join the hold.

    Claude Code 2.1.299 has already appended the assistant row by the time it
    prints the turn's ``result`` (measured: 9/9 turns, short answers and long
    ones), so ``result`` is where the hold ends. Waiting for process exit
    instead is no longer a small extra delay: the CLI now keeps the process
    alive after the turn until the background work the agent launched finishes
    (``docs/en/headless``, "Background tasks at exit"), then takes another turn
    with the outcome. Measured on a 20s background command, the answer reached
    the chat 25.6s after it was printed — the whole turn looked frozen, and the
    completion report it exists to deliver landed with it instead of arriving
    live.
    """

    result_proves_durability = True

    def is_terminal_candidate(self, event: dict, frames: list[FlowData]) -> bool:
        if event.get("type") != "assistant":
            return False
        raw_message = event.get("message")
        message = raw_message if isinstance(raw_message, dict) else {}
        content = message.get("content")
        has_tool_use = isinstance(content, list) and any(
            isinstance(block, dict) and block.get("type") == "tool_use" for block in content
        )
        has_chat = any(frame.attributes.get("element-type") == FlowElementType.CHAT for frame in frames)
        return has_chat and not has_tool_use and message.get("stop_reason") not in {"tool_use", "pause_turn"}

    def is_continuation(self, event_type: str) -> bool:
        return event_type in {"assistant", "user"}


class ClaudeCLIStreamWorker(AgenticWorker):
    """Streaming Claude CLI worker using ``--output-format stream-json``.

    The class is intentionally stateless beyond ``_session_id`` and ``_proc``
    so callers can reuse a single instance across turns if they want, but the
    default usage is one-instance-per-turn (spawned by ``AgenticProcess.prompt``).
    """

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._process_run_id: str | None = None
        self._cancel_requested = False
        self._cancelled_gracefully = False
        self._stdin_open = False
        #: The CLI's own word for what it is doing (``session_state_changed``:
        #: ``running`` / ``idle`` / ``requires_action``); ``None`` until it has said
        #: anything, which is also what a CLI that predates the event looks like.
        self._session_state: str | None = None
        #: Set when the user ended the background work a parked worker was waiting on (see
        #: :meth:`stop_parked`): the process exiting is what they asked for, not a crash or an abort.
        self._stopped_while_parked = False
        #: Ids of the background work the CLI reports as still running
        #: (``background_tasks_changed`` carries the COMPLETE current set).
        self._background_task_ids: set[str] = set()
        #: Background work ended while the CLI was idle, and its own turn to report it has not started yet.
        self._report_due = False
        #: CronCreate jobs still scheduled, by the CLI's job id. Not in ``background_tasks_changed``,
        #: so built from the tool calls: create adds; delete, a one-shot's fire or expiry removes.
        self._cron_jobs: dict[str, ClaudeCronJob] = {}
        #: Schedule tool calls waiting for their result: tool_use id → (tool name, input).
        self._schedule_calls: dict[str, tuple[str, dict]] = {}
        #: The self-paced /loop's one pending wakeup (``scheduledFor``, epoch seconds), or None.
        self._pending_wakeup: float | None = None
        #: Id of the session-title request the CLI has not answered yet, or None.
        self._title_request_id: str | None = None
        #: What the CLI was started with (``AgenticProcess.turn_launch_options``), set by whoever starts it;
        #: none of it can change while the process lives.
        self.launch_options: str | None = None
        self._result_seen = False
        self._result_ok = False  # the turn's result came back without is_error
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=40)
        self._auth_failure, self._failure_taken = None, False  # (code, message): a 401/403 or "Not logged in"

    @property
    def session_state(self) -> str | None:
        return self._session_state

    @property
    def parked(self) -> bool:
        """Idle between turns, kept alive for background work, a scheduled job or the session title.

        The CLI answered and went ``idle`` but its stdin is still open: the one state
        in which a NEW user message can be written to this same process and answered
        in about a second while the background work carries on. False while a turn
        runs, once stdin is closed (the process is exiting), after a stop was asked
        for, and for a CLI that never reported its state.
        """
        proc = self._proc
        return (
            proc is not None
            and proc.returncode is None
            and self._stdin_open
            and self._session_state == "idle"
            and not self._cancel_requested
        )

    @property
    def parked_for_title(self) -> bool:
        """Parked, and only the session title is still to come: nothing the agent started is running."""
        return self.parked and self._only_title_left

    async def stop_parked(self) -> bool:
        """End a parked worker and whatever it is waiting on. False if it was not parked.

        There is no turn to interrupt: the CLI is idle, alive only for work the agent left running
        (a dev server, a watcher) or for the session title. Ending it means ending the process, so the process tree goes
        with it — SIGTERM first, as the CLI documents, then the usual escalation.

        One that waits only for the title is let to exit by itself: the CLI holds no work, and a server
        the agent detached (``nohup ... &``) must outlive it, as it does when the title arrives.
        """
        if not self.parked:
            return False
        only_title_left = self._only_title_left
        self._stopped_while_parked = True
        self._cancel_requested = True
        if not (only_title_left and await self._exited_on_closed_stdin()):
            await self._terminate_process()
        return True

    async def _exited_on_closed_stdin(self) -> bool:
        """Close stdin, which an idle CLI answers by exiting. False when it did not within the kill path's grace."""
        self._close_stdin()
        try:
            await asyncio.wait_for(self._proc.wait(), CANCEL_GRACE_SECONDS)
        except asyncio.TimeoutError:
            logger.warning("claude did not exit when its stdin closed; escalating to kill")
            return False
        return True

    def claim_for_message(self) -> bool:
        """Take the parked worker for one new turn. No await between check and claim.

        Two requests racing to deliver a message must not both see ``parked``: the
        state flips to ``running`` here, before either of them can yield to the loop.
        The CLI confirms with its own ``running`` a moment later.
        """
        if not self.parked:
            return False
        self._session_state = "running"
        return True

    async def write_user_message(self, text: str) -> bool:
        """Write one stream-json user message to the live CLI. False when it could not be written."""
        proc = self._proc
        if proc is None or proc.stdin is None or not self._stdin_open:
            return False
        message = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            await proc.stdin.drain()
        except Exception:
            logger.warning("ClaudeCLIStreamWorker: writing a message to the parked CLI failed", exc_info=True)
            return False
        return True

    @property
    def cancelled_gracefully(self) -> bool:
        """True when the CLI honoured the interrupt control request itself.

        The cancel choke point (``_http_cancel_prompt``) skips the flowpad
        abort sidecar marker in that case — the CLI already recorded the
        interrupted tool calls in its own session JSONL, so a replay marker
        would duplicate the abort.
        """
        return self._cancelled_gracefully

    # ── AgenticWorker contract ────────────────────────────────────────────────

    async def execute(
        self,
        prompt: str,
        context: AgenticContext,
    ) -> AsyncIterator[FlowData]:
        self._process_run_id = None
        self._stopped_while_parked = False
        self._session_state = None
        self._background_task_ids = set()
        self._report_due = False
        # ``--resume`` restores the session's cron jobs and the new stream never announces them.
        self._cron_jobs = await self._restored_cron_jobs(context)
        self._schedule_calls = {}
        self._pending_wakeup = None
        self._title_request_id = None
        self._result_seen = self._result_ok = False
        self._auth_failure, self._failure_taken = None, False
        self._stderr_tail.clear()
        # A turn must never start on a token we already know is dead — the CLI
        # would renew it inside this request and, if that renewal is slow, give
        # up and hand the user a raw 401. One file read on every healthy turn;
        # yields a STATUS frame (so the chat shows the wait) only when it renews.
        async for fd in ensure_fresh_before_turn():
            yield fd
        _maybe_prune_debug_logs()
        try:
            # stdin_payload is always a string in production (the stream-json
            # user message); test fakes may pass None to run stdin-less.
            argv, env, stdin_payload = self._build_spawn(context, prompt)
        except WorkerSpawnError as e:
            # Surface the message on the chat stream, then propagate so the
            # turn runner latches status=FAILED + start_failure.
            yield error_frame(str(e))
            raise
        if context.follows_definition and context.system_prompt_file:
            argv.extend(await asyncio.to_thread(fresh_instructions_flags, env))

        # A cancel that landed before spawn stops the process creation.
        if self._cancel_requested:
            yield abort_status_frame()
            yield final_end_frame()
            return

        logger.info("ClaudeCLIStreamWorker: launching %s", " ".join(argv))
        self._process_run_id = stamp_cli_run_id(env)

        try:
            self._proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=context.workdir,
                env=env,
                stdin=asyncio.subprocess.PIPE if stdin_payload is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=STREAM_JSON_LINE_LIMIT_BYTES,
                start_new_session=True,  # its own OS session, apart from the backend's (worker_identity)
            )
        except Exception as e:
            logger.exception("ClaudeCLIStreamWorker: spawn failed")
            message = f"spawn failed: {e}"
            yield error_frame(message)
            raise WorkerSpawnError("claude", message) from e
        await worker_spawned(self, self._proc)

        # A cancel that landed while the spawn was pending found no process to signal.
        if self._cancel_requested:
            await self._terminate_process()
            yield abort_status_frame()
            yield final_end_frame()
            return

        # Deliver the prompt over stdin and KEEP the pipe open — it's the
        # channel ``close_session()`` uses for the graceful interrupt.
        if stdin_payload is not None:
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(stdin_payload.encode("utf-8"))
                await self._proc.stdin.drain()
                self._stdin_open = True
            except Exception as e:
                logger.warning("ClaudeCLIStreamWorker: stdin prompt write failed: %s", e)

        # Drain stderr in the background so the OS pipe buffer never fills.
        stderr_task = asyncio.create_task(self._drain_stderr(self._proc))
        durability_gate = _TranscriptDurabilityGate()
        subagent_tasks = ClaudeSubagentTasks()
        cancelled = False

        try:
            assert self._proc.stdout is not None
            async for line in self._proc.stdout:
                # ``line`` is bytes including the trailing newline. Parse the
                # JSON once per line and reuse the event dict for conversion,
                # session-id capture, and the durability gate — a line can be
                # up to 4 MB, so a re-parse per concern is not free.
                decoded = line.decode("utf-8", errors="replace")
                event = stream_event(decoded)
                frames = convert_event(event) + subagent_tasks.frames_for(event) if event is not None else []
                for fd in frames:
                    # Capture session_id from the first ``system:init`` event.
                    if self._session_id is None and fd.attributes.get("subtype") == "init":
                        sid = event.get("session_id") if event else None
                        if isinstance(sid, str) and sid:
                            self._session_id = sid
                self._observe_session_events(event)
                self._close_stdin_when_finished()
                for fd in durability_gate.feed(event, frames):
                    # Reclassify here too, not only on the drain path: the gate
                    # releases a turn's RESULT at the turn's own ``result``, so
                    # an interrupted turn's error result now reaches the chat
                    # from this loop and would otherwise paint a user-initiated
                    # stop as a crash.
                    yield self._reclassify_cancelled(self._humanize_auth_error(fd))
        except asyncio.CancelledError:
            # Caller cancelled the async iteration — propagate after cleanup.
            cancelled = True
            await self._terminate_process()
            raise
        finally:
            # Always wait for the subprocess to settle so we don't leak zombies.
            if self._proc:
                await wait_for_asyncio_process_or_kill_tree(
                    self._proc,
                    CANCEL_GRACE_SECONDS,
                    run_id=self._process_run_id,
                )

            stderr_task.cancel()
            try:
                await stderr_task
            except asyncio.CancelledError:
                pass

            # The process has settled, so its provider transcript cannot trail
            # stdout any further. Release the terminal answer + result/end in
            # their original order. A cancelled consumer receives no late data.
            if not cancelled:
                for fd in durability_gate.drain():
                    # A user-requested cancel is not an error: the CLI reports
                    # the interrupted turn's result as ``is_error``; reclassify
                    # so the chat renders an abort, not a crash.
                    yield self._reclassify_cancelled(self._humanize_auth_error(fd))

            # If Claude exited cleanly without emitting a ``result`` event (which
            # would have produced ``<flow-end>`` via the converter), emit our own
            # terminator so downstream parsers always see a close.
            # The converter emits END after RESULT; if Claude crashed or was
            # killed before RESULT, we still owe the consumer an END frame.
            if self._stopped_while_parked:
                # No turn was running, so nothing was aborted and nothing crashed: the user ended
                # the background work. The process exiting needs no frame of its own.
                pass
            elif not cancelled and self._cancel_requested:
                # Canonical turn-abort STATUS: marks in-flight tool calls
                # terminated in the chat grouping (same shape as the durable
                # sidecar marker replay).
                yield abort_status_frame()
            elif self._proc and self._proc.returncode != 0 and not self._only_title_left:
                # (A process that dies after its answer, waiting for the title, failed no turn.)
                yield status_frame(
                    "exit-error",
                    f"claude exited with code {self._proc.returncode}",
                )
            yield final_end_frame()

    async def close_session(self) -> None:
        """Stop the in-flight turn — graceful interrupt first, kill as backstop.

        Writes the Claude Code ``control_request/interrupt`` frame on the open
        stdin pipe; the CLI aborts the turn itself (recording the interrupted
        tool calls in its session JSONL) and emits a ``result`` — which makes
        ``execute()`` close stdin, so the process exits and ``proc.wait()``
        returns. Escalates to the legacy SIGTERM → grace → SIGKILL only when
        the CLI doesn't wind down within the existing ``CANCEL_GRACE_SECONDS``
        (the same budget the kill path already used — no new/raised timeout).

        A worker parked for its title has no turn to interrupt: its process just ends.
        """
        if self.parked_for_title:
            self._cancelled_gracefully = await self.stop_parked()
            return
        self._cancel_requested = True
        proc = self._proc
        if proc is not None and proc.returncode is not None:
            # Already exited before we touched it — Stop raced a turn that was
            # completing on its own. The CLI wrote its own ending; nothing was
            # interrupted, so this is graceful. Without this the exited process
            # fails the `returncode is None` gate below, falls through to
            # `_terminate_process`, and leaves `_cancelled_gracefully` False —
            # which makes `cancel-prompt` write a durable abort marker for a
            # turn that finished normally, and the marker replays forever as a
            # phantom "turn aborted". Same pre-signal check codex already makes
            # (`wound_down_cleanly = process.returncode is not None`).
            self._cancelled_gracefully = True
            return
        if proc is not None and proc.returncode is None and self._stdin_open:
            control = {
                "type": "control_request",
                "request_id": f"flowpad-interrupt-{self._process_run_id or id(self)}",
                "request": {"subtype": "interrupt"},
            }
            try:
                assert proc.stdin is not None
                proc.stdin.write((json.dumps(control) + "\n").encode("utf-8"))
                await proc.stdin.drain()
            except Exception:
                logger.warning("claude interrupt control_request write failed; escalating to kill", exc_info=True)
            else:
                try:
                    await asyncio.wait_for(proc.wait(), CANCEL_GRACE_SECONDS)
                except asyncio.TimeoutError:
                    logger.warning("claude ignored interrupt control_request; escalating to kill")
                else:
                    self._cancelled_gracefully = True
                    return
        await self._terminate_process()

    def get_session_id(self) -> str | None:
        return self._session_id

    def manages_history(self) -> bool:
        # Claude writes its own JSONL; session_history.load_session_history
        # rehydrates from it on demand.
        return True

    # ── Internals ─────────────────────────────────────────────────────────────

    @staticmethod
    def _options_from_context(context: AgenticContext) -> ClaudeAgentOptions:
        """Translate an already-prepared turn context into raw Claude options."""
        # Resume takes priority — when ``resume_session_id`` is set, attach
        # ``--resume <sid>``. Otherwise honour ``context.session_id`` (a
        # pre-allocated UUID the caller wants Claude to use) so transcript
        # discovery doesn't race the first ``system:init`` event.
        #
        # Fork (``--resume <source> --fork-session --session-id <new>``):
        # ``ClaudeAgentOptions`` wants ``session_id=<new>`` and
        # ``fork_session_id=<source>``. Mapping from ``AgenticContext`` puts
        # the source on ``resume_session_id`` and the new id on ``session_id``.
        resume_sid = context.resume_session_id
        fresh_sid = context.session_id if not resume_sid else None
        is_fork = bool(context.fork_session and resume_sid and context.session_id)
        if is_fork:
            opts_session_id = context.session_id  # new id
            opts_fork_source = resume_sid  # source id
        else:
            opts_session_id = resume_sid or fresh_sid
            opts_fork_source = None
        # Headless turns use --print/stream-json and process instruction assets.
        # The prepared context carries the same model and effort choices as the PTY.
        options = ClaudeAgentOptions(
            workdir=context.workdir,
            env_vars=dict(context.env_vars) if context.env_vars else None,
            model=context.model,
            permission_mode=context.permission_mode,
            session_id=opts_session_id,
            resume=bool(resume_sid),
            fork_session_id=opts_fork_source,
            output_format="stream-json",
            print_mode=True,
            effort=context.effort,
            add_dirs=list(context.add_dirs),
            plugin_dirs=list(context.plugin_dirs),
            disallowed_tools=context.disallowed_tools,
            allowed_tools=context.allowed_tools,
            ignore_user_instructions=context.ignore_user_instructions,
            # Debug is ALWAYS on for the headless per-turn spawn, redirected to
            # a file we own. This is not a tuning knob: the CLI's own auth /
            # token-refresh failures are only ever explained by this stream,
            # and every incident so far has been diagnosed after the fact —
            # when the CLI's own ``~/.claude/debug/`` copy had already been
            # pruned by its ``.last-cleanup`` pass. The cost is a small file
            # per turn; stderr stays empty (measured), so nothing extra is
            # logged on the normal path. Per-turn vs per-session naming is the
            # ``claude_debug_session_log`` toplog switch — see
            # ``_turn_debug_file``.
            debug=True,
            debug_file=_turn_debug_file(opts_session_id),
            # verbose=True is auto-enabled by ClaudeAgentOptions when
            # output_format == "stream-json".
        )
        # Launch-only, so they are stamped rather than passed: the headless
        # path must carry the same per-process MCP the PTY path does.
        options.mcp_config_json = context.mcp_config_json
        options.mcp_strict = context.mcp_strict
        options.browser_extension = context.browser_extension
        return options

    def _build_spawn(
        self,
        context: AgenticContext,
        prompt: str,
    ) -> tuple[list[str], dict[str, str], str]:
        """Build (argv, env, stdin payload) via ``ClaudeAgentOptions``.

        Argument order matches the other three vendors — ``(context, prompt)``.
        Claude used to take them the other way round, which made the workers'
        one genuinely shared hook the one thing a shared ``execute()`` could
        not call uniformly.

        The prompt rides stdin as a stream-json user message
        (``--input-format stream-json``) so the open pipe doubles as the
        graceful-interrupt channel for ``close_session()``.

        Raises :class:`WorkerSpawnError` when claude is not installed (no
        harness capability discovered) or its executable can't be resolved on
        the spawn PATH.
        """
        opts = self._options_from_context(context)
        opts.system_prompt_file = context.system_prompt_file
        # No argv instruction — the prompt is delivered over stdin (below) so
        # the pipe stays open as the graceful-interrupt channel.
        argv = opts.cli_cmd(instruction=None)
        argv.extend(["--input-format", "stream-json"])
        # Opt in to summarized thinking BEFORE the first user message.
        #
        # On Opus 5 -- and every 5-series / 4.7+ model -- the API defaults
        # ``thinking.display`` to "omitted", so thinking blocks come back with an
        # EMPTY ``thinking`` field carrying only a signature. ``event_to_flowdata``
        # drops an empty block outright (``if not thinking: continue``), so no
        # REASONING frame is ever minted and the activity line sits on the coarse
        # "Working..." label for the whole deliberation -- FLOWPAD-2098.
        #
        # There is NO CLI flag for this, and ``--settings showThinkingSummaries``
        # does not reach it: the CLI reads that setting only on the interactive
        # path (gated behind ``if (!isNonInteractive)``), so under ``-p`` it is
        # unreachable -- measured, not inferred. The only way in is this control
        # request on the stream-json input channel, which is already open here
        # because the prompt itself rides stdin. Ordering matters: it goes out
        # ahead of the turn, and the CLI answers with a ``control_response``.
        control_request = {
            "type": "control_request",
            "request_id": f"set-thinking-{uuid4().hex[:8]}",
            "request": {
                "subtype": "set_max_thinking_tokens",
                "max_thinking_tokens": context.max_thinking_tokens,
                "thinking_display": "summarized",
            },
        }
        stdin_payload = (
            json.dumps(control_request)
            + "\n"
            + json.dumps(
                {
                    "type": "user",
                    "message": {"role": "user", "content": [{"type": "text", "text": prompt}]},
                }
            )
            + "\n"
        )
        if not context.resume_session_id:
            # Under ``--print --input-format stream-json`` the CLI never titles a
            # session by itself (its interactive auto-title is off; measured on 2.1.310:
            # a headless first turn leaves no ``ai-title`` row while a PTY one does).
            # The Agent SDK host asks for it with this control request; ``persist``
            # makes the CLI append the native ``ai-title`` row the naming adapter reads.
            self._title_request_id = f"session-title-{uuid4().hex[:8]}"
            CTRL_REQUEST_GENERATE_SESSION_TITLE = {
                "type": "control_request",
                "request_id": self._title_request_id,
                "request": {"subtype": "generate_session_title", "description": prompt, "persist": True},
            }
            stdin_payload += json.dumps(CTRL_REQUEST_GENERATE_SESSION_TITLE) + "\n"
        env_from_opts = dict(opts.env_vars)

        # Start from os.environ so the CLI can find its creds, home. Strip the
        # parent Claude Code session's markers (CLAUDE_CODE_CHILD_SESSION turns
        # the worker's transcript saving off). Context env_vars win (except the discovered capability bin
        # folder stays first on PATH); argv[0] is pinned to the discovered
        # absolute executable so a stripped backend service PATH can't break
        # the spawn.
        from flow_sdk.claude_env import without_inherited_claude_session  # noqa: PLC0415

        base_env = without_inherited_claude_session(os.environ)
        env = build_worker_spawn_env("claude", env_from_opts, base_env=base_env, os_only=context.ignore_user_env)
        # The CLI's own report of whether it is running a turn or idle between them
        # (documented: ``CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS``, which works with
        # ``--print --output-format stream-json --verbose`` — exactly these flags). It is
        # what tells a parked worker from a busy one without counting turns.
        env["CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS"] = "1"
        # A subagent's text and thinking too, not only its tool calls (FLOWPAD-2352). The variable, not
        # ``--forward-subagent-text``: a CLI older than 2.1.211 ignores it instead of refusing to start.
        env["CLAUDE_CODE_FORWARD_SUBAGENT_TEXT"] = "1"
        argv = resolve_worker_argv0("claude", argv, env)
        return argv, env, stdin_payload

    async def _drain_stderr(self, proc: asyncio.subprocess.Process) -> None:
        """Read and log stderr so the pipe buffer never fills.

        stderr is verbose in ``--debug`` mode; in the default path it's mostly
        empty. We log at DEBUG level so it's visible during investigation but
        doesn't clutter normal runs.
        """
        if proc.stderr is None:
            return
        try:
            async for line in proc.stderr:
                decoded = line.decode("utf-8", errors="replace").rstrip()
                if decoded:
                    logger.warning("claude stderr: %s", decoded)
                    self._stderr_tail.append(decoded)
                    self._fail_auth(classify_auth(decoded))
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.warning("stderr drain error", exc_info=True)

    def _fail_auth(
        self, failure: tuple[str, str] | None
    ) -> None:  # first wins; reported at the turn's end, never a kill
        if failure and self._auth_failure is None:
            self._auth_failure = failure

    def turn_succeeded(self) -> bool:
        return self._result_ok

    def turn_failure(self):
        """Taken once: a refused credential, or exit ≠ 0 before any result (not a user stop, not killed from outside)."""
        from flow_sdk.builtin.agentic_process.launch_health import LaunchError  # noqa: PLC0415

        proc, ended = self._proc, self._result_seen or self._cancel_requested or self._stopped_while_parked
        crashed = (
            proc is not None
            and proc.returncode not in (None, 0)
            and not ended
            and not is_recoverable_worker_interruption(proc.returncode)
        )
        # A 401 the CLI retried past (a token renewed mid-turn) is not a failure: the turn answered.
        if self._failure_taken or self._result_ok or not (self._auth_failure or crashed):
            return None
        self._failure_taken = True
        code, message = self._auth_failure or (
            "cli_crashed",
            f"claude exited with code {proc.returncode} before answering",
        )
        return LaunchError.of(code, message, "claude"), message if self._auth_failure else "\n".join(self._stderr_tail)

    async def _terminate_process(self) -> None:
        """SIGTERM → grace → SIGKILL. Safe to call multiple times."""
        proc = self._proc
        if proc is None:
            return
        await terminate_asyncio_process_tree(
            proc,
            CANCEL_GRACE_SECONDS,
            run_id=self._process_run_id,
        )

    def _observe_session_events(self, event: dict | None) -> None:
        """Mirror the CLI's own typed signals: its state, the result, its background work, its scheduled jobs."""
        if event is None:
            return
        if event.get("type") == "result":
            self._result_seen = True
            self._result_ok = not event.get("is_error")
        elif event.get("type") == "control_response":
            self._observe_control_response(event)
        self._fail_auth(classify_auth(event))
        subtype = event.get("subtype")
        if subtype == "session_state_changed":
            state = event.get("state")
            if isinstance(state, str) and state:
                self._session_state = state
                self._report_due = False
        elif subtype == "task_notification":
            self._report_due = self._session_state == "idle"
        elif subtype == "background_tasks_changed":
            tasks = event.get("tasks")
            if isinstance(tasks, list):
                self._background_task_ids = {
                    task["task_id"] for task in tasks if isinstance(task, dict) and task.get("task_id")
                }
        self._observe_cron_jobs(event)

    def _observe_control_response(self, event: dict) -> None:
        """The session-title request was answered: the title is saved, or the CLI could not make one."""
        response = event.get("response")
        if isinstance(response, dict) and response.get("request_id") == self._title_request_id:
            self._title_request_id = None

    def _observe_cron_jobs(self, event: dict) -> None:
        """Track the jobs the CLI's scheduler holds (CronCreate / CronDelete / ScheduleWakeup).

        They are not in ``background_tasks_changed``, so they are read from the tool calls and
        their results; a fire is a turn the scheduler starts (``command_lifecycle``) and names no job.
        """
        etype = event.get("type")
        if etype == "assistant":
            for block in content_blocks(event):
                if block.get("type") == "tool_use" and block.get("name") in SCHEDULE_TOOLS and block.get("id"):
                    self._schedule_calls[block["id"]] = (block["name"], block.get("input") or {})
        elif etype == "user":
            self._observe_schedule_results(event)
        elif etype == "command_lifecycle" and event.get("state") == "started":
            self._observe_scheduled_fire(time.time())

    def _observe_schedule_results(self, event: dict) -> None:
        """Apply a schedule tool call once its result says it succeeded."""
        result = event.get("tool_use_result")
        result = result if isinstance(result, dict) else {}
        for block in content_blocks(event):
            if block.get("type") != "tool_result":
                continue
            call = self._schedule_calls.pop(block.get("tool_use_id"), None)
            if call is None or block.get("is_error"):
                continue
            name, args = call
            if name == "CronCreate":
                job = cron_job_from_result(result, seen_at=time.time())
                if job is not None:
                    self._cron_jobs[job.id] = job
            elif name == "CronDelete":
                self._cron_jobs.pop(str(result.get("id") or args.get("id")), None)
            elif name == "ScheduleWakeup":
                scheduled_for = result.get("scheduledFor")
                stop = args.get("stop") or not isinstance(scheduled_for, (int, float))
                self._pending_wakeup = None if stop else scheduled_for / 1000

    def _observe_scheduled_fire(self, now: float) -> None:
        """A turn the scheduler started. It names no job, so drop whatever the CLI has dropped by now:
        a one-shot whose fire time has come, an expired recurring job, a due wakeup."""
        self._cron_jobs = {job_id: job for job_id, job in self._cron_jobs.items() if job.ends_at > now}
        if self._pending_wakeup is not None and self._pending_wakeup <= now:
            self._pending_wakeup = None

    @property
    def _keeps_alive(self) -> bool:
        """What the CLI still has to do with no turn running: background work, its report or a scheduled job."""
        return bool(
            self._background_task_ids or self._report_due or self._cron_jobs or self._pending_wakeup is not None
        )

    @property
    def _awaits_title(self) -> bool:
        """The answered turn's session title is still to come. A failed turn waits for none: its process
        ends, so a retry starts a new one that reads the credentials again."""
        return self._title_request_id is not None and self._result_ok

    @property
    def _only_title_left(self) -> bool:
        """The CLI is idle and has nothing left to do but the title."""
        return self._session_state == "idle" and self._awaits_title and not self._keeps_alive

    @staticmethod
    async def _restored_cron_jobs(context: AgenticContext) -> dict[str, ClaudeCronJob]:
        """The cron jobs ``--resume`` brings back for this session; none for a fresh one."""
        if not context.resume_session_id:
            return {}
        path = get_session_jsonl_path(context.resume_session_id)
        if path is None:
            return {}
        return await asyncio.to_thread(restored_cron_jobs, path, time.time())

    def _close_stdin_when_finished(self) -> None:
        """Close stdin once there is nothing left for this process to do.

        Streaming-input mode keeps the CLI alive after a turn, waiting for more
        stdin; closing it is what makes the process exit and the stream reach EOF.
        With the CLI's state events that moment is ``idle`` with no work left — NOT the turn's ``result``: the CLI prints ``result`` while a
        background command it started is still running, and a process that exits
        then takes that command (and the report the agent owes the user when it
        ends) with it. While work is running the process is parked instead — see
        :attr:`parked` — and ``claude -p`` keeps it alive on its own account.

        A scheduled job (a CronCreate job, a pending wakeup) counts as work left: it
        fires only while the process lives, and a closed stdin exits the CLI at once —
        the hourly check that fired once and never again (2026-10-15).

        So does the report of work that ended while the CLI was idle: the CLI says the
        work is gone a moment before the turn that reports it starts, and that turn may
        launch more. Closed in between, the process lives on for the new work but takes
        no message, and the chat reads "Working" until that work ends (2026-12-28).

        The session title counts too: the CLI makes it beside the turn, and one that
        exits first never writes the ``ai-title`` row.

        A CLI that never reports its state cannot be parked, so it is closed at
        ``result``. A stop that was asked for closes at ``idle`` whatever is still running.
        """
        if not self._result_seen:
            return
        work_left = self._keeps_alive or self._awaits_title
        if self._session_state is None:
            self._close_stdin()
        elif self._session_state == "idle" and (self._cancel_requested or not work_left):
            self._close_stdin()

    def _close_stdin(self) -> None:
        """Close the child's stdin pipe (idempotent)."""
        if not self._stdin_open:
            return
        self._stdin_open = False
        proc = self._proc
        if proc is None or proc.stdin is None:
            return
        try:
            proc.stdin.close()
        except Exception:
            logger.debug("claude stdin close failed", exc_info=True)

    def _humanize_auth_error(self, fd: FlowData) -> FlowData:
        """Replace the CLI's raw auth 401 with something a user can act on.

        The CLI synthesizes this text itself (``model: "<synthetic>"``, no
        request id) and it reads like a developer console line —
        ``Failed to authenticate. API Error: 401 OAuth access token has expired.
        Re-authenticate to continue.`` — which is what a Flowpad user saw when
        this first happened. Rewriting it is the same move
        ``_reclassify_cancelled`` makes for aborts: the CLI's own status text
        translated into the surface's terms.

        The raw text is logged verbatim, never swallowed. With the pre-flight in
        place this path should be unreachable for plain expiry, so reaching it
        means something ELSE rejected the credential (revoked, signed out
        elsewhere, rotated on the shared account) — worth a WARNING every time.
        """
        # Two carriers, because the CLI reports the same failure twice: as the
        # assistant CHAT text, and again inside the terminal RESULT frame's
        # ``result`` field (``_convert_result`` keeps that one as a dict).
        # Rewriting only the first would leave the raw string reachable.
        if isinstance(fd.flow_value, str):
            if "API Error: 401" not in fd.flow_value:
                return fd
            raw, carrier = fd.flow_value, "chat"
        elif isinstance(fd.flow_value, dict) and isinstance(fd.flow_value.get("result"), str):
            if "API Error: 401" not in fd.flow_value["result"]:
                return fd
            raw, carrier = fd.flow_value["result"], "result"
        else:
            return fd

        logger.warning(
            "claude auth error surfaced to the user (%s frame), raw text: %s",
            carrier,
            raw.strip(),
        )
        if carrier == "chat":
            fd.flow_value = _AUTH_ERROR_TEXT
        else:
            fd.flow_value = {**fd.flow_value, "result": _AUTH_ERROR_TEXT}
        return fd

    def _reclassify_cancelled(self, fd: FlowData) -> FlowData:
        """Downgrade an interrupted turn's error RESULT to ``outcome=aborted``.

        The CLI reports a ``control_request/interrupt``-ed turn as
        ``subtype=error_during_execution, is_error=true``; without this, the
        chat would paint a user-initiated stop as a crash.
        """
        if (
            self._cancel_requested
            and fd.attributes.get("element-type") == FlowElementType.RESULT
            and fd.attributes.get("outcome") == "error"
            and AGENT_OWNER_ATTRIBUTE not in fd.attributes
        ):
            fd.attributes["outcome"] = "aborted"
            fd.attributes[TURN_TERMINATED_ATTR] = "true"
        return fd


# ── Module helpers ────────────────────────────────────────────────────────────


DEBUG_LOG_RETENTION_SECONDS = 7 * 86400
_DEBUG_PRUNE_INTERVAL_SECONDS = 3600.0
_last_debug_prune = 0.0

# Toplog switch for the debug-file granularity. OFF (the default) is one file
# per TURN; turning the tag on reverts to one file per SESSION, the shape the
# CLI itself uses. A toplog tag rather than a setting because this is a
# debugging knob with the same lifecycle as a trace stream: flip it for the
# session you're chasing, flip it back. It reads through ``toplog.is_on``, so
# the master switch gates it too — with toplog disabled you always get per-turn.
SESSION_DEBUG_LOG_TAG = "claude_debug_session_log"


def _debug_dir():
    return get_instance_settings().logs_dir / "claude-cli-debug"


async def _prune_debug_logs() -> None:
    """Drop per-turn debug logs older than the retention window.

    We redirect the CLI's debug stream into a directory we own precisely so its
    own ``.last-cleanup`` pass can't delete the log of the incident we're trying
    to explain — which means retention is now ours to do. A tool-using turn
    writes ~17 KB (measured), so this is not about disk pressure; it's about not
    growing without bound on boxes that run for weeks.

    Detached and off the turn's path: a spawn never waits on it.
    """
    try:
        debug_dir = _debug_dir()
        if not debug_dir.is_dir():
            return
        cutoff = time.time() - DEBUG_LOG_RETENTION_SECONDS
        dropped = 0
        for path in debug_dir.glob("*.txt"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    dropped += 1
            except OSError:
                continue
        if dropped:
            logger.info("claude debug-log retention: removed %d file(s)", dropped)
    except Exception:
        logger.warning("claude debug-log retention failed", exc_info=True)


def _maybe_prune_debug_logs() -> None:
    """Kick off a retention sweep at most hourly, riding the spawn path.

    Deliberately not a scheduled job: the only time these files accumulate is
    when turns run, so the turn is the natural trigger and nothing has to tick
    in the background. ``abs`` so a backwards clock step (these sandboxes
    suspend and resume) can't park the next sweep in the future forever.
    """
    global _last_debug_prune
    now = time.time()
    if abs(now - _last_debug_prune) < _DEBUG_PRUNE_INTERVAL_SECONDS:
        return
    _last_debug_prune = now
    asyncio.create_task(_prune_debug_logs())


def _turn_debug_file(session_id: str | None) -> str | None:
    """Path for this turn's ``--debug-file``, under the instance logs dir.

    Default is one file per TURN, not per session: the failure worth capturing
    is the first turn after an idle gap, and the recovery turn follows ~30s
    later — a session-keyed name lets that second turn clobber the evidence.
    That is why the slow-token-refresh investigation moved off session naming,
    and why per-turn stays the default.

    Turning the ``claude_debug_session_log`` toplog tag on restores the
    session-keyed name (one file per session, every turn writing the same
    path) for when you'd rather read one continuous stream than stitch a
    directory of files together. It is read per turn, so flipping the tag —
    from Python, the frontend, ``POST /api/v1/toplog/on``, or by editing
    ``toplog.json`` — takes effect on the next turn without a restart.

    Returns ``None`` if the logs dir can't be resolved, in which case the CLI
    falls back to its own ``~/.claude/debug/`` (still better than nothing).
    """
    from datetime import datetime, timezone

    try:
        logs_dir = get_instance_settings().logs_dir / "claude-cli-debug"
        logs_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.warning("could not resolve claude debug dir", exc_info=True)
        return None
    name = session_id or "nosession"
    if toplog.is_on(SESSION_DEBUG_LOG_TAG):
        return str(logs_dir / f"{name}.txt")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
    return str(logs_dir / f"{name}-{stamp}.txt")
