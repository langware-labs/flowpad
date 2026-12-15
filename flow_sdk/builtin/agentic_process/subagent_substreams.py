"""A session's subagents, as the composer lists them, decided from its live frames (FLOWPAD-2352).

The frames say which agent produced them (``owned_by_agent``) and when a subagent's turn ends: its
own RESULT and END (``cli_drivers/subagent_envelope.py``). What follows from them is kept here: which
subagents the session has, whether each runs, finished or stopped, how often it started again and what
it last said. The process publishes the list as ``subagents`` on its API data, so the UI only renders
it and the CLI and agents read the same list.

The list lives in memory, per process, like ``background_work``: a backend restart forgets it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import AGENT_OWNER_ATTRIBUTE
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData, FlowElementType
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.transcript_analyzer.entry import EntryKind

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

_TURN_END_TYPES = frozenset({FlowElementType.RESULT, FlowElementType.END})
#: The list shows one line of what a subagent last said, and goes out with every process broadcast.
_LAST_WORDS_LIMIT = 200


class SubagentState(StrEnum):
    RUNNING = "running"
    DONE = "done"
    STOPPED = "stopped"


class SpawnedSubagentState(DataSpec):
    """One subagent of a live session, as its process lists it."""

    #: The ``tool-use-id`` of the call that first started it; its frames carry it as ``owned_by_agent``.
    id: str
    #: How the caller described it, else its type; "" when neither is known.
    name: str = ""
    #: How its latest run stands. ``None``: its turn has not ended, so it runs for as long as the main one does.
    state: SubagentState | None = None
    #: How many times it started again after its turn ended: a resumed subagent is a new run.
    runs: int = 0
    #: When its latest run started, on the host's clock (ISO 8601); "" when no frame said.
    started_at: str = ""
    #: Its last reply, else what the call that launched it answered; its first ``_LAST_WORDS_LIMIT`` characters.
    last_words: str = ""
    #: Whether its CLI streamed any of its own output: Codex and OpenCode stream none.
    has_output: bool = False


@dataclass
class _TrackedSubagent:
    id: str
    name: str = ""
    state: SubagentState | None = None
    #: Whether its latest RESULT reported a failure: its END then means stopped, not done.
    failed: bool = False
    runs: int = 0
    started_at: str = ""
    has_output: bool = False
    #: Its latest reply, as the deltas of one message arrived.
    reply: list[str] = field(default_factory=list)
    reply_message: str = ""
    #: Whether its latest frame was a reply, so a delta that follows continues it.
    replying: bool = False
    #: What the call that launched it answered.
    answer: str = ""

    def read_owned_frame(self, frame: FlowData) -> bool:
        """Read one of its own frames. True when it ended, started again or showed its first output."""
        kind = frame.element_type
        changed = False
        if kind == FlowElementType.RESULT:
            self.failed = frame.attributes.get("outcome") == "error"
        elif kind == FlowElementType.END:
            self.state = SubagentState.STOPPED if self.failed else SubagentState.DONE
            changed = True
        elif self.state in (SubagentState.DONE, SubagentState.STOPPED) and _starts_a_turn(frame):
            self.state = SubagentState.RUNNING
            self.runs += 1
            self.started_at = frame.created_time
            changed = True
        if kind == FlowElementType.CHAT:
            self.take_reply(frame)
        self.replying = kind == FlowElementType.CHAT
        if kind not in _TURN_END_TYPES and not self.has_output:
            self.has_output = True
            changed = True
        return changed

    def read_launch(self, frame: FlowData) -> bool:
        """Read the call that launched it. True when that named it anew."""
        name = str(frame.attributes.get("agent-description") or "")
        changed = name != self.name
        self.name = name
        self.started_at = self.started_at or frame.created_time
        return changed

    def take_reply(self, frame: FlowData) -> None:
        text = _frame_text(frame)
        message = _message_id(frame)
        if not (self.replying and message and message == self.reply_message):
            self.reply = []
        self.reply.append(text)
        self.reply_message = message


class SubagentSubstreams:
    """One process's subagents, nested ones included, as one flat list in start order."""

    def __init__(self) -> None:
        self._agents: dict[str, _TrackedSubagent] = {}

    def feed(self, frame: FlowData) -> bool:
        """Read one live frame. True when the list changed: a subagent came, ended, started
        again, was named or showed its first output. Its words change often; they are read when it
        is listed."""
        owner = str(frame.attributes.get(AGENT_OWNER_ATTRIBUTE) or "")
        call_id = str(frame.attributes.get("tool-use-id") or "")
        changed = False
        if owner:
            changed = self._track_subagent(owner)
            changed = self._agents[owner].read_owned_frame(frame) or changed
        if call_id and _launches_a_subagent(frame):
            changed = self._track_subagent(call_id) or changed
            changed = self._agents[call_id].read_launch(frame) or changed
        elif call_id in self._agents and frame.element_type == FlowElementType.TOOL_RESULT:
            self._agents[call_id].answer = _frame_text(frame)
        return changed

    def snapshot(self) -> list[SpawnedSubagentState]:
        return [
            SpawnedSubagentState(
                id=agent.id,
                name=agent.name,
                state=agent.state,
                runs=agent.runs,
                started_at=agent.started_at,
                last_words=("".join(agent.reply) or agent.answer).strip()[:_LAST_WORDS_LIMIT],
                has_output=agent.has_output,
            )
            for agent in self._agents.values()
        ]

    def _track_subagent(self, call_id: str) -> bool:
        """Track the subagent ``call_id`` started. True when that adds it to the list."""
        added = call_id not in self._agents
        self._agents.setdefault(call_id, _TrackedSubagent(id=call_id))
        return added


def _launches_a_subagent(frame: FlowData) -> bool:
    return (
        frame.element_type == FlowElementType.TOOL_CALL
        and (_transcript_entry(frame).get("kind") or frame.attributes.get("subtype")) == EntryKind.AGENT_SPAWN
    )


def _starts_a_turn(frame: FlowData) -> bool:
    return frame.element_type == FlowElementType.USER_MESSAGE and frame.attributes.get("is-meta") != "true"


def _message_id(frame: FlowData) -> str:
    """The message a reply belongs to: deltas of one message share it."""
    return str(_transcript_entry(frame).get("entry_id") or "")


def _transcript_entry(frame: FlowData) -> dict[str, object]:
    entry = (frame.process_entry or {}).get("transcript_entry")
    return entry if isinstance(entry, dict) else {}


def _frame_text(frame: FlowData) -> str:
    return frame.flow_value if isinstance(frame.flow_value, str) else ""


_PROCESS_SUBAGENTS: dict[str, SubagentSubstreams] = {}


def listed_subagents(process_id: str) -> list[SpawnedSubagentState]:
    """What ``process_id`` lists now; empty for a process that never had a subagent."""
    tracked = _PROCESS_SUBAGENTS.get(process_id)
    return tracked.snapshot() if tracked else []


def forget_subagents(process_id: str) -> None:
    """``process_id`` went away: drop its list."""
    _PROCESS_SUBAGENTS.pop(process_id, None)


async def observe_subagent_frame(process: AgenticProcess, frame: FlowData) -> None:
    """Feed one live frame to ``process``'s subagent list; when the list changed, the process is
    broadcast so every reader sees it. A process gets a list with its first subagent."""
    key = str(process.id)
    tracked = _PROCESS_SUBAGENTS.get(key)
    if tracked is None and (frame.attributes.get(AGENT_OWNER_ATTRIBUTE) or _launches_a_subagent(frame)):
        tracked = _PROCESS_SUBAGENTS[key] = SubagentSubstreams()
    if tracked is not None and tracked.feed(frame):
        await process.notify_updated()
