"""PtyRegistry — the backend-owned connection-membership FSM for PTYs.

One ``PtyState`` per running PTY (keyed by ``PtyKey``) holds its output ``seq``,
its stream file, and — the membership state — which WebSocket connections are
ATTACHED (receive live output) vs DETACHED (parked, WS dropped). The PTY process
is decoupled from any connection, so a dropped socket never kills the shell.

The FSM is driven entirely by the WS lifecycle (see server/routes/websocket.py):
  - ``on_ws_connect``    : DETACHED → ATTACHED  (resume; reconnect of same id)
  - ``on_ws_disconnect`` : ATTACHED → DETACHED  (park; transport drop, kept)
  - ``attach`` / ``generate_session`` : NONE → ATTACHED  (client opens a terminal)
  - ``close_for_connection`` : explicit close — destroys the PtyState if last
Output fan-out (pty_actions.on_pty_output) delivers to ``attached_connections``
only. The frontend declares intent once on open and otherwise just renders.

Two bounded reapers exist (``cleanup_expired_sessions``): a PtyState with no
attached connections for > TTL is closed; a parked connection that does not
reconnect within a grace is dropped from ``detached_connections``. Only the
second runs in production — server startup schedules ``start_cleanup_task()``
with no TTL, so the loop is ``reap_parked_connections`` alone and no PTY is ever
closed by it (``server/app.py::_start_pty_parked_reaper``).
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from flow_sdk.compute.providers.compute_provider import ComputeProvider

logger = logging.getLogger(__name__)

# Identity of one PtyState in the registry: (compute_node_id, provider_node_id, shell_id).
# This is the registry's 3-tuple key — distinct from the provider's own 2-tuple
# (provider_node_id, session_id) used inside compute providers.
PtyKey = Tuple[str, str, str]


#: Where the shell id sits in a ``PtyKey``.
_SHELL_ID_PART = 2


_OUTPUT_SLOT_S = 10
_OUTPUT_SLOTS = 6


class PtyState(BaseModel):
    """Persistent server-side state for one PTY: its identity, output seq, and
    the set of WebSocket connections currently attached (subscribed to output).

    Survives client reconnects — the PTY process is decoupled from any single
    connection, so a dropped socket never kills the shell.
    """

    pty_key: PtyKey  # (compute_node_id, provider_node_id, shell_id)
    # Connection-membership FSM. A connection is in exactly one state per PtyState:
    #   ATTACHED  → in attached_connections, receives live output
    #   DETACHED  → in detached_connections, parked (WS dropped) — auto-restored on
    #               reconnect of the same connection_id; reaped after a grace
    #   NONE      → in neither (never subscribed, or explicitly closed)
    attached_connections: set[str] = Field(default_factory=set)
    detached_connections: dict[str, float] = Field(default_factory=dict)  # connection_id -> detached_at
    created_at: float = Field(default_factory=time.time)
    last_attached_at: float = Field(default_factory=time.time)
    last_detached_at: Optional[float] = None
    shell_id: Optional[str] = None
    #: Kept alive whoever watches: a process that must outlive its viewers (a deployment's loop) is
    #: never reaped as an orphan or evicted at the cap (``pin``).
    pinned: bool = False
    last_input_at: float = 0.0  # monotonic
    has_unsent_text: bool = False  # typed or pasted, and no Enter since: gone with the program
    name: Optional[str] = None  # Display name for the session
    terminal_id: Optional[str] = None
    last_seq_received: Optional[int] = None
    seq: int = 0  # Monotonic output-chunk counter (activity signal; no data stored)
    #: Bytes printed per 10-second slot, the last minute only: what a window-freeze report asks for
    #: ("which terminal was printing, and how much"). Counted, never logged per chunk.
    output_bytes: dict[int, int] = Field(default_factory=dict)
    # Persisted stream seq at the start of this OS PTY generation. Composer
    # readiness scans only frames after this boundary so a pre-restart banner
    # or trust screen cannot authorize input into the new process.
    generation_start_seq: int = 0
    # Seq at which this generation's composer was first confirmed ready.
    # Readiness is a property of the GENERATION ("this TUI booted past its
    # interstitials"), so it is latched once rather than re-derived from a
    # trailing slice of screen traffic on every turn — the vendor repaints its
    # ready-marker only on a full composer redraw, which a working session can
    # easily leave megabytes behind. Stale by construction after a respawn:
    # ``generation_start_seq`` advances past it, and the comparison fails.
    composer_ready_seq: Optional[int] = None
    compute_node_id: Optional[str] = None
    cols: int = 80
    rows: int = 24
    provider_session_data: Dict[str, Any] = Field(default_factory=dict)
    pty_stream_file: Any = None
    output_queues: list = Field(default_factory=list)  # asyncio.Queue feeds for Pty.output()
    # Composer-readiness subscribers need the persisted output sequence beside
    # each chunk so their subscribe-then-snapshot handoff can discard overlap.
    sequenced_output_queues: list = Field(default_factory=list)

    model_config = ConfigDict(arbitrary_types_allowed=True)

    def next_seq(self, nbytes: int = 0) -> int:
        """Advance and return the monotonic output-chunk counter; ``nbytes`` is the chunk's size."""
        self.seq += 1
        if nbytes:
            slot = int(time.time() // _OUTPUT_SLOT_S)
            if slot not in self.output_bytes:  # a new slot: let go of those older than a minute
                self.output_bytes = {s: n for s, n in self.output_bytes.items() if s > slot - _OUTPUT_SLOTS}
            self.output_bytes[slot] = self.output_bytes.get(slot, 0) + nbytes
        return self.seq

    def note_input(self, data: bytes) -> None:
        """What goes to the program. A longer escape sequence is the terminal's own answer (focus, cursor position) or
        moves the cursor: neither use nor text, unless it is a paste."""
        paste = data.startswith(b"\x1b[200~")
        if data[:1] == b"\x1b" and len(data) > 1 and not paste and data != b"\x1b\r":
            return
        self.last_input_at = time.monotonic()
        if data == b"\x03" or (data.endswith(b"\r") and not data.endswith(b"\x1b\r")):
            self.has_unsent_text = False
        elif paste or (data[:1] >= b" " and data != b"\x7f"):
            self.has_unsent_text = True

    def output_last_minute(self) -> int:
        """Bytes this PTY printed in the last minute."""
        oldest = int(time.time() // _OUTPUT_SLOT_S) - _OUTPUT_SLOTS
        return sum(n for s, n in dict(self.output_bytes).items() if s > oldest)

    def mark_attached(self, connection_id: str) -> None:
        """The single membership-add invariant: a connection becomes ATTACHED.

        Joins the output set, drops any parked (DETACHED) entry, refreshes
        activity, and disarms the orphan TTL (there is now a live viewer).
        """
        self.attached_connections.add(connection_id)
        self.detached_connections.pop(connection_id, None)
        self.last_attached_at = time.time()
        self.last_detached_at = None

    @property
    def connection_id(self) -> Optional[str]:
        """Backward compatibility: return first connection or None"""
        return next(iter(self.attached_connections)) if self.attached_connections else None

    @property
    def is_attached(self) -> bool:
        """Check if any client is attached"""
        return len(self.attached_connections) > 0


def _signal_session_queues(session: "PtyState") -> None:
    """Put the ``None`` close sentinel on every queue this session feeds.

    Both lists, deliberately: ``output()`` iterators read ``output_queues``
    while ``wait_for_composer_ready`` registers on ``sequenced_output_queues``,
    and a waiter on either one hangs if only the other is signalled.

    Mirrors ``PtyState._signal_output_queues`` but takes the session directly,
    because the caller has already popped it out of ``states``.
    """
    if not (session.output_queues or session.sequenced_output_queues):
        return
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        return
    if loop.is_closed():
        return
    for q in list(session.output_queues) + list(session.sequenced_output_queues):
        try:
            asyncio.run_coroutine_threadsafe(q.put(None), loop)
        except Exception:  # noqa: BLE001 - a doomed queue must not block teardown
            logger.debug("[PtyRegistry] close sentinel not delivered to a queue", exc_info=True)


@dataclass
class _Eviction:
    """A session out of ``states`` whose OS process is still to be torn down."""

    session: PtyState
    compute_provider: Optional["ComputeProvider"]
    close_shell: Callable[[str], Awaitable[None]]
    task: Optional[asyncio.Task] = None
    reopened: bool = False


class PtyRegistry:
    """Singleton manager for PTY sessions with persistence and cleanup.

    Manages PTY session lifecycle:
    - Session creation and storage
    - Attach/detach tracking
    - TTL-based cleanup for expired sessions
    """

    _instance: Optional["PtyRegistry"] = None

    def __init__(self):
        """Initialize the PTY session manager."""
        self.states: Dict[PtyKey, PtyState] = {}
        self._evicting: Dict[PtyKey, _Eviction] = {}
        self._cleanup_task: Optional[asyncio.Task] = None
        logger.info("[PtyRegistry] Initialized")

    @classmethod
    def get_instance(cls) -> "PtyRegistry":
        """Get singleton instance of PtyRegistry."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset singleton instance (useful for testing)."""
        if cls._instance and cls._instance._cleanup_task:
            cls._instance._cleanup_task.cancel()
        cls._instance = None

    async def generate_session(
        self,
        pty_key: PtyKey,
        compute_node_id: str,
        connection_id: str | None,
        cols: int = 80,
        rows: int = 24,
    ) -> PtyState:
        """Get existing session or create new one.

        Args:
            pty_key: (compute_node_id, provider_node_id, shell_id) tuple
            compute_node_id: Compute node ID
            connection_id: WebSocket connection ID
            cols: Terminal columns
            rows: Terminal rows

        Returns:
            PtyState for the session
        """
        if pty_key in self.states:
            session = self.states[pty_key]
            session.compute_node_id = compute_node_id
            if connection_id is not None:
                session.attached_connections.add(connection_id)
                session.detached_connections.pop(connection_id, None)
            session.last_attached_at = time.time()
            session.last_detached_at = None
            session.cols = cols
            session.rows = rows
            logger.info(
                f"PTY session retrieved: pty_key={pty_key} connection_id={connection_id}"
                f" total_connections={len(session.attached_connections)} age_seconds={time.time() - session.created_at:.1f}"
            )
            return session

        # Create new session
        session = PtyState(
            pty_key=pty_key,
            cols=cols,
            rows=rows,
        )
        if connection_id is not None:
            session.attached_connections.add(connection_id)
        self.states[pty_key] = session

        logger.info(
            f"PTY session created: pty_key={pty_key} connection_id={connection_id} total_sessions={len(self.states)}"
        )

        return session

    async def get_session(self, pty_key: PtyKey) -> Optional[PtyState]:
        """Get existing session by key.

        Args:
            pty_key: (compute_node_id, provider_node_id, shell_id) tuple

        Returns:
            PtyState if found, None otherwise
        """
        session = self.states.get(pty_key)
        if session:
            logger.debug(f"PTY session retrieved: pty_key={pty_key}")
        else:
            logger.debug(f"PTY session not found: pty_key={pty_key}")
        return session

    async def attach(self, pty_key: PtyKey, connection_id: str) -> PtyState:
        """Attach to existing PTY session.

        Args:
            pty_key: (compute_node_id, provider_node_id, shell_id) tuple
            connection_id: WebSocket connection ID

        Returns:
            PtyState for the session

        Raises:
            KeyError: If session not found
        """
        session = self.states.get(pty_key)
        if not session:
            logger.error(f"PTY session not found for attach: pty_key={pty_key}")
            raise KeyError(f"Session {pty_key} not found")

        session.mark_attached(connection_id)
        logger.info(
            f"PTY session reattached: pty_key={pty_key} connection_id={connection_id}"
            f" total_connections={len(session.attached_connections)}"
        )
        return session

    async def detach(self, pty_key: PtyKey, connection_id: Optional[str] = None) -> None:
        """Remove a connection from the session.

        Args:
            pty_key: (compute_node_id, provider_node_id, shell_id) tuple
            connection_id: Specific connection to detach (if None, detaches all)
        """
        session = self.states.get(pty_key)
        if not session:
            logger.warning(f"PTY session not found for detach: pty_key={pty_key}")
            return

        if connection_id:
            session.attached_connections.discard(connection_id)
            logger.info(f"[PtyRegistry] Detached connection {connection_id} from session {pty_key}")
        else:
            session.attached_connections.clear()
            logger.info(f"[PtyRegistry] Detached all connections from session {pty_key}")

        # Only mark as detached if no connections remain
        if len(session.attached_connections) == 0:
            session.last_detached_at = time.time()

        logger.info(
            f"PTY session detached: pty_key={pty_key} remaining_connections={len(session.attached_connections)}"
        )

    async def close_for_connection(self, pty_key: PtyKey, connection_id: str) -> None:
        """Remove a connection and only destroy the session if no connections remain.

        Args:
            pty_key: (compute_node_id, provider_node_id, shell_id) tuple
            connection_id: The connection requesting the close
        """
        session = self.states.get(pty_key)
        if not session:
            logger.warning(f"PTY session not found for close_for_connection: pty_key={pty_key}")
            return

        session.attached_connections.discard(connection_id)
        logger.info(
            f"[PtyRegistry] Connection {connection_id} closed on session {pty_key}, "
            f"remaining connections: {len(session.attached_connections)}"
        )

        if len(session.attached_connections) == 0:
            await self.close_session(pty_key)

    async def on_ws_disconnect(self, connection_id: str, reason: str = "unknown") -> None:
        """WS-lifecycle transition: PARK this connection on every PtyState.

        Called from the WebSocket disconnect handler. Moves the connection from
        ATTACHED → DETACHED (it stops receiving output) but KEEPS the
        subscription, so a reconnect of the same connection_id auto-restores
        delivery via ``on_ws_connect``. The PTY process is never touched.

        ``reason`` names how the transport ended (clean close frame vs abort,
        FLOWPAD-1935) so a long park in a field log carries its own cause.
        """
        now = time.time()
        for pty_key, state in list(self.states.items()):
            if connection_id in state.attached_connections:
                state.attached_connections.discard(connection_id)
                state.detached_connections[connection_id] = now
                if len(state.attached_connections) == 0:
                    state.last_detached_at = now  # arms the orphan TTL
                logger.info(
                    f"[PtyRegistry] Parked connection {connection_id} on {pty_key} "
                    f"(attached={len(state.attached_connections)} detached={len(state.detached_connections)} "
                    f"reason={reason})"
                )

    async def on_ws_connect(self, connection_id: str) -> None:
        """WS-lifecycle transition: RESUME this connection on every PtyState.

        Called from the WebSocket accept handler. Moves the connection from
        DETACHED → ATTACHED on any PtyState it had a parked subscription for, so
        live output resumes with no client action. Idempotent and safe for a
        brand-new connection (no parked entries → no-op).
        """
        for pty_key, state in list(self.states.items()):
            if connection_id in state.detached_connections:
                state.mark_attached(connection_id)
                logger.info(
                    f"[PtyRegistry] Resumed connection {connection_id} on {pty_key} "
                    f"(attached={len(state.attached_connections)})"
                )

    def unpinned(self) -> dict[str, "PtyState"]:
        """The terminals that may end when nobody uses them, by shell id. A deployed agent's never does."""
        return {key[_SHELL_ID_PART]: state for key, state in list(self.states.items()) if not state.pinned}

    def pin(self, shell_id: str) -> bool:
        """Keep *shell_id*'s PTY alive whoever watches it; whether one is live to pin."""
        found = False
        for key, state in self.states.items():
            if key[2] == shell_id:
                state.pinned = found = True
        return found

    def detach_session(self, pty_key: PtyKey) -> Optional[PtyState]:
        """Synchronously remove a PTY session from ``states`` and wake queue waiters.

        Used by both ``close_session`` and ``start_machine_pty_session``'s cap
        eviction so FIFO accounting drops immediately without waiting for slow
        OS process termination (~0.4s per live PTY).
        """
        session = self.states.pop(pty_key, None)
        if session is not None:
            # Wake every waiter BEFORE teardown, or a ``q.get()`` blocks forever (nothing will put again).
            # Here, not in ``PtyState.close()``: several session-death paths reach this method and skip close().
            _signal_session_queues(session)
        return session

    def owe_teardown(
        self,
        pty_key: PtyKey,
        session: PtyState,
        compute_provider: Optional["ComputeProvider"],
        close_shell: Callable[[str], Awaitable[None]],
    ) -> None:
        """Remember the teardown owed for a detached *session*: the provider keys its OS process by shell
        id, so until ``finish_eviction`` a relaunch of this shell would be handed the old one."""
        self._evicting.setdefault(pty_key, _Eviction(session, compute_provider, close_shell))

    async def finish_eviction(self, pty_key: PtyKey, *, reopening: bool = False) -> None:
        """Run, or join, the teardown owed for *pty_key*. ``reopening`` keeps its Shell open: a new
        session is about to start on it."""
        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        eviction = self._evicting.get(pty_key)
        if eviction is None:
            return
        eviction.reopened = eviction.reopened or reopening
        if eviction.task is None:
            eviction.task = create_detached_task(
                self._teardown_evicted(pty_key, eviction), name=f"pty-evict-{pty_key[_SHELL_ID_PART]}"
            )
        await asyncio.shield(eviction.task)

    async def _teardown_evicted(self, pty_key: PtyKey, eviction: _Eviction) -> None:
        try:
            try:
                await self.teardown_session(pty_key, eviction.session, compute_provider=eviction.compute_provider)
            finally:
                if not eviction.reopened:
                    await eviction.close_shell(pty_key[_SHELL_ID_PART])
        finally:
            self._evicting.pop(pty_key, None)

    async def teardown_session(
        self,
        pty_key: PtyKey,
        session: PtyState,
        *,
        compute_provider: Optional["ComputeProvider"] = None,
    ) -> None:
        """Tear down an already-detached PTY session (record, stream file, OS process)."""
        compute_node_id, provider_node_id, shell_id = pty_key

        # Transition shell session record to CLOSED
        try:
            from flow_sdk.builtin.shell import close_shell_record, get_shell_record

            record = get_shell_record(shell_id)
            if record:
                close_shell_record(record)
        except Exception as e:
            logger.warning(f"[PtyRegistry] Error closing shell session record {shell_id}: {e}")

        # Delete PTY stream file if present
        if session.pty_stream_file:
            try:
                session.pty_stream_file.delete()
            except Exception as e:
                logger.warning(f"[PtyRegistry] Error deleting PTY stream file for {shell_id}: {e}")

        # Close PTY via provider
        try:
            if compute_provider is not None and provider_node_id:
                await compute_provider.close_pty_session(provider_node_id, shell_id)
            else:
                from flow_sdk.builtin.faas.compute_node import ComputeNode

                # Get compute node and close PTY
                compute_node = await ComputeNode.get_by_id(compute_node_id)
                if compute_node and compute_node.node_provider_id:
                    await compute_node.compute_provider.close_pty_session(compute_node.node_provider_id, shell_id)
        except Exception as e:
            logger.warning(f"[PtyRegistry] Error closing PTY {pty_key}: {e}")

        logger.info(f"PTY session closed: pty_key={pty_key} total_sessions={len(self.states)}")

    async def close_session(self, pty_key: PtyKey) -> None:
        """Close and remove PTY session.

        Args:
            pty_key: (compute_node_id, provider_node_id, shell_id) tuple
        """
        session = self.detach_session(pty_key)
        if not session:
            logger.warning(f"PTY session not found for close: pty_key={pty_key}")
            return
        await self.teardown_session(pty_key, session)

    async def close_all_sessions(self) -> int:
        """Close every live PTY tracked by this backend.

        Factory reset must run this while the current ComputeNode rows still
        exist: ``close_session`` resolves each row to the provider that owns the
        OS child. Clearing the registry without going through that provider
        would orphan the worker processes.

        Returns:
            Number of sessions present when teardown began.
        """
        pty_keys = list(self.states)
        for pty_key in pty_keys:
            await self.close_session(pty_key)
        for pty_key in list(self._evicting):
            await self.finish_eviction(pty_key)
        if pty_keys:
            logger.info("[PtyRegistry] Closed all sessions: count=%d", len(pty_keys))
        return len(pty_keys)

    def is_expired(self, session: PtyState, ttl_seconds: int) -> bool:
        """Check if session has been detached for longer than TTL.

        Args:
            session: Session to check
            ttl_seconds: Time-to-live in seconds

        Returns:
            True if session is expired, False otherwise
        """
        if session.pinned or session.last_detached_at is None:
            return False  # Pinned, or currently attached

        elapsed = time.time() - session.last_detached_at
        return elapsed > ttl_seconds

    async def cleanup_expired_sessions(self, ttl_seconds: int = 900, detach_grace_seconds: int = 900) -> int:
        """Close orphaned PtyStates and reap stale parked subscriptions.

        Two bounded, explicit reapers:
          1. Orphan TTL — a PtyState with no ATTACHED connections for > ttl_seconds
             is closed (PTY killed). ``last_detached_at`` arms this when the last
             connection parks or detaches.
          2. Detach grace — a DETACHED connection that hasn't reconnected within
             detach_grace_seconds is dropped from ``detached_connections`` (its
             page/socket is gone for good), so long-lived PtyStates can't
             accumulate stale parked ids.

        Args:
            ttl_seconds: Orphan TTL in seconds (default: 15 minutes)
            detach_grace_seconds: How long a parked subscription survives without
                reconnecting (default: 15 minutes)

        Returns:
            Number of sessions closed
        """
        expired_count = 0
        expired_keys = [pty_key for pty_key, session in self.states.items() if self.is_expired(session, ttl_seconds)]

        for pty_key in expired_keys:
            await self.close_session(pty_key)
            expired_count += 1

        # Reap stale parked subscriptions on the PtyStates still live.
        self.reap_parked_connections(detach_grace_seconds)

        if expired_count > 0:
            logger.info(
                f"PTY cleanup completed: expired_count={expired_count} total_sessions={len(self.states)} ttl_seconds={ttl_seconds}"
            )

        return expired_count

    def reap_parked_connections(self, detach_grace_seconds: int = 900) -> int:
        """Drop parked ids that did not reconnect within the grace. Never touches a PTY.

        A page reload mints a new connection id (``ConnectionManager.id`` is per
        page load), so the id it parked on every shell it watched can never come
        back — only this reaper removes it. Synchronous on purpose: no ``await``,
        so it cannot interleave with ``on_ws_disconnect`` / ``close_session``.

        Returns:
            Number of parked ids dropped
        """
        now = time.time()
        reaped = 0
        for pty_key, session in self.states.items():
            stale = [cid for cid, since in session.detached_connections.items() if now - since > detach_grace_seconds]
            if not stale:
                continue
            # Rebuild rather than pop: a dict keeps its table after pop, so the
            # bytes would stay even once the entries are gone.
            session.detached_connections = {
                cid: since for cid, since in session.detached_connections.items() if cid not in stale
            }
            reaped += len(stale)
            logger.info(f"[PtyRegistry] Reaped {len(stale)} stale parked connection(s) from {pty_key}")
        return reaped

    async def start_cleanup_task(
        self,
        interval_seconds: int = 120,
        ttl_seconds: int | None = None,
        detach_grace_seconds: int = 900,
    ) -> None:
        """Start the background reaper loop.

        With ``ttl_seconds=None`` (the default, what server startup uses) the loop
        runs only ``reap_parked_connections`` — it never closes a PTY. Passing a
        TTL also arms the orphan close (``cleanup_expired_sessions``), which is a
        product decision that has not been taken: an unpinned agent shell whose
        viewer left would be killed 15 minutes later.

        Args:
            interval_seconds: Sweep interval in seconds (default: 2 minutes)
            ttl_seconds: Orphan TTL in seconds, or None to leave the orphan close off
            detach_grace_seconds: How long a parked id survives without reconnecting (default: 15 minutes)
        """
        if self._cleanup_task and not self._cleanup_task.done():
            logger.warning("[PtyRegistry] Cleanup task already running")
            return

        async def cleanup_loop():
            logger.info(
                f"[PtyRegistry] Starting cleanup task (interval: {interval_seconds}s, TTL: {ttl_seconds}s, "
                f"detach grace: {detach_grace_seconds}s)"
            )
            while True:
                try:
                    await asyncio.sleep(interval_seconds)
                    if ttl_seconds is None:
                        self.reap_parked_connections(detach_grace_seconds)
                    else:
                        await self.cleanup_expired_sessions(ttl_seconds, detach_grace_seconds)
                except asyncio.CancelledError:
                    logger.info("[PtyRegistry] Cleanup task cancelled")
                    break
                except Exception as e:
                    logger.error(f"[PtyRegistry] Error in cleanup task: {e}", exc_info=True)

        self._cleanup_task = asyncio.create_task(cleanup_loop(), name="pty-parked-reaper")
        logger.info("[PtyRegistry] Cleanup task started")

    async def stop_cleanup_task(self) -> None:
        """Stop background cleanup task."""
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            logger.info("[PtyRegistry] Cleanup task stopped")


# Global singleton instance
pty_registry = PtyRegistry.get_instance()
