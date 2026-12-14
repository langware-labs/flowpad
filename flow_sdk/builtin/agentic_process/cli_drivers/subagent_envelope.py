"""Which agent a live frame belongs to, and how a subagent's turn ends (FLOWPAD-2352).

A subagent's frames carry ``owned_by_agent``: the ``tool-use-id`` of the call that started it.
Its turn ends like the main one, with a RESULT and an END, owned by it.
"""

from __future__ import annotations

from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import final_end_frame
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData, FlowDataType, FlowElementType
from flow_sdk.transcript_analyzer.derive import derive_entry
from flow_sdk.transcript_analyzer.entries import AgentSpawnEntry, ToolResultEntry
from flow_sdk.transcript_analyzer.entry import TranscriptEntry

#: Which subagent produced a frame: the ``tool-use-id`` of the call that started it. Main-agent
#: frames do not carry it, so a live frame matches the same frame replayed from the transcript.
AGENT_OWNER_ATTRIBUTE = "owned_by_agent"


def stamp_owning_agent(call_id: str, frames: list[FlowData]) -> list[FlowData]:
    """Say which subagent produced ``frames``; an empty ``call_id`` (the main agent) leaves them as they
    are, and so does a frame that already names its agent (a nested subagent's turn end)."""
    if call_id:
        for frame in frames:
            frame.attributes.setdefault(AGENT_OWNER_ATTRIBUTE, call_id)
    return frames


def subagent_turn_end(call_id: str, *, failed: bool) -> list[FlowData]:
    """A subagent's turn ending: the result and end frames a main turn ends with, owned by it."""
    result = FlowData(
        flow_value={},
        attributes={
            "element-type": FlowElementType.RESULT,
            "data-type": FlowDataType.OBJECT,
            "outcome": "error" if failed else "success",
            "subtype": "subagent",
        },
    )
    return stamp_owning_agent(call_id, [result, final_end_frame()])


class SubagentTurnEnds:
    """Ends a subagent's turn when the call that launched it returns. True for every CLI but Claude,
    whose background and resumed subagents outlive that call."""

    def __init__(self) -> None:
        self._launches: set[str] = set()

    def frames_for(self, entries: list[TranscriptEntry]) -> list[FlowData]:
        ends: list[FlowData] = []
        for entry in entries:
            launch = derive_entry(entry)  # some parsers emit a plain tool call that refines into a launch
            if isinstance(launch, AgentSpawnEntry):
                self._launches.add(launch.tool_use_id)
            elif isinstance(entry, ToolResultEntry) and entry.tool_use_id in self._launches:
                self._launches.discard(entry.tool_use_id)
                ends += subagent_turn_end(entry.tool_use_id, failed=entry.is_error)
        return ends
