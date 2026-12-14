"""Which agent a live frame belongs to (FLOWPAD-2352).

A subagent's frames carry ``owned_by_agent``: the ``tool-use-id`` of the call that started it.
"""

from __future__ import annotations

from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData

#: Which subagent produced a frame: the ``tool-use-id`` of the call that started it. Main-agent
#: frames do not carry it, so a live frame matches the same frame replayed from the transcript.
AGENT_OWNER_ATTRIBUTE = "owned_by_agent"


def stamp_owning_agent(call_id: str, frames: list[FlowData]) -> list[FlowData]:
    """Say which subagent produced ``frames``; an empty ``call_id`` (the main agent) leaves them as they are."""
    if call_id:
        for frame in frames:
            frame.attributes[AGENT_OWNER_ATTRIBUTE] = call_id
    return frames
