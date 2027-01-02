"""Whether the call a permission prompt asked about has its result.

``PermissionRequest`` names no call id, so the call is found by what it runs.
"""

from __future__ import annotations

import json
from pathlib import Path

from flow_sdk.builtin.agentic_process.cli_drivers.claude.claude_cron_job import content_blocks

#: The call is written within moments of its prompt, before or after it.
_BEFORE_ASK_BYTES = 256 * 1024


def call_answered(path: Path, tool_name: str, tool_input: dict, offset: int) -> bool:
    """The newest ``tool_name`` call with ``tool_input`` has a result written after byte ``offset``."""
    start = max(0, offset - _BEFORE_ASK_BYTES)
    try:
        with path.open("rb") as fh:
            fh.seek(start)
            lines = fh.read().split(b"\n")
    except OSError:
        return False
    call_id, answered = None, set()
    for line in lines:
        start += len(line) + 1  # now the next line's place
        if b'"tool_use"' not in line and b'"tool_result"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the first line, cut by the seek, or the last one, still being written
        for block in content_blocks(entry):
            if block.get("type") == "tool_use" and (block.get("name"), block.get("input")) == (tool_name, tool_input):
                call_id = block.get("id")
            elif block.get("type") == "tool_result" and start > offset:
                answered.add(block.get("tool_use_id"))
    return call_id in answered
