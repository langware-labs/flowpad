"""A session's subagents, as the composer lists them, decided from its live frames (FLOWPAD-2352).

The frames say which agent produced them (``owned_by_agent``) and when a subagent's turn ends: its
own RESULT and END (``cli_drivers/subagent_envelope.py``). What follows from them is kept here: which
subagents this turn has, whether each runs, finished or stopped, how often it started again and what
it last said. The process publishes the list as ``subagents`` on its API data, so the UI only renders
it and the CLI and agents read the same list.

The list lives in memory, per process, like ``background_work``: a backend restart forgets it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import AGENT_OWNER_ATTRIBUTE
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData, FlowElementType
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.transcript_analyzer.entry import EntryKind

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

#: OpenCode wraps a task's answer in this envelope.
_TASK_RESULT = re.compile(r"<task_result>([\s\S]*?)</task_result>")
_TURN_END_TYPES = frozenset({FlowElementType.RESULT, FlowElementType.END})


class SubagentState(StrEnum):
    RUNNING = "running"
    DONE = "done"
    STOPPED = "stopped"


class SubagentSubstream(DataSpec):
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
    #: Its last reply, else what the call that launched it answered.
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
        text = frame.flow_value if isinstance(frame.flow_value, str) else ""
        message = _message_id(frame)
        if not (self.replying and message and message == self.reply_message):
            self.reply = []
        self.reply.append(text)
        self.reply_message = message


class SubagentSubstreams:
    """One process's subagents: this turn's, and any still running from an earlier one, nested ones
    included, as one flat list in start order."""

    def __init__(self) -> None:
        self._agents: dict[str, _TrackedSubagent] = {}
        self._this_turn: set[str] = set()

    def new_turn(self) -> bool:
        """The user sent a turn: the list starts over, keeping the subagents still running. True when
        that dropped one."""
        dropped = any(self._agents[call_id].state is not SubagentState.RUNNING for call_id in self._this_turn)
        self._this_turn = set()
        return dropped

    def feed(self, frame: FlowData) -> bool:
        """Read one live frame. True when the list changed: a subagent came or left, ended, started
        again, was named or showed its first output. Its words change often; they are read when it
        is listed."""
        owner = str(frame.attributes.get(AGENT_OWNER_ATTRIBUTE) or "")
        call_id = str(frame.attributes.get("tool-use-id") or "")
        changed = False
        if owner:
            changed = self._list_in_this_turn(owner)
            changed = self._agents[owner].read_owned_frame(frame) or changed
        if call_id and _launches_a_subagent(frame):
            changed = self._list_in_this_turn(call_id) or changed
            changed = self._agents[call_id].read_launch(frame) or changed
        elif call_id in self._agents and frame.element_type == FlowElementType.TOOL_RESULT:
            self._agents[call_id].answer = _task_answer(frame)
        elif not owner and _starts_a_turn(frame):
            changed = self.new_turn()
        return changed

    def snapshot(self) -> list[SubagentSubstream]:
        return [
            SubagentSubstream(
                id=agent.id,
                name=agent.name,
                state=agent.state,
                runs=agent.runs,
                started_at=agent.started_at,
                last_words=("".join(agent.reply) or agent.answer).strip(),
                has_output=agent.has_output,
            )
            for agent in self._agents.values()
            if self._is_listed(agent)
        ]

    def _is_listed(self, agent: _TrackedSubagent) -> bool:
        return agent.id in self._this_turn or agent.state is SubagentState.RUNNING

    def _list_in_this_turn(self, call_id: str) -> bool:
        """Count the subagent ``call_id`` started in this turn. True when that adds it to the list."""
        agent = self._agents.get(call_id)
        added = agent is None or not self._is_listed(agent)
        self._agents.setdefault(call_id, _TrackedSubagent(id=call_id))
        self._this_turn.add(call_id)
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


def _task_answer(frame: FlowData) -> str:
    text = frame.flow_value if isinstance(frame.flow_value, str) else ""
    wrapped = _TASK_RESULT.search(text)
    return (wrapped.group(1) if wrapped else text).strip()


_PROCESS_SUBAGENTS: dict[str, SubagentSubstreams] = {}


def start_subagent_turn(process_id: str) -> None:
    """The user sent ``process_id`` a turn: its list starts over, keeping the subagents still running."""
    tracked = _PROCESS_SUBAGENTS.get(process_id)
    if tracked is not None:
        tracked.new_turn()


def listed_subagents(process_id: str) -> list[SubagentSubstream]:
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
