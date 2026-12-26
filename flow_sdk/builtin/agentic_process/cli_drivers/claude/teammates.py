"""Which of the session's teammates are idle? Read from Claude's transcript.

A teammate (an ``Agent`` launched with a ``name``) lives until it is shut down, and
Claude's ``Stop`` hook lists it as ``running`` all that time, also when it has nothing
to do. It says it stopped in an ``idle_notification`` with an ``idleReason``; one
without a reason is an interim report from a teammate that goes on. A ``SendMessage``
gives it work again.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from flow_sdk.builtin.agentic_process.cli_drivers.claude.claude_cron_job import content_blocks

_MARKS = (b'"Agent"', b'"SendMessage"', b"idle_notification")
_NOTICE = re.compile(r'<teammate-message teammate_id="[^"]+"[^>]*>\s*(?=\{"type":"idle_notification")')
_decode = json.JSONDecoder().raw_decode


def idle_teammates(path: Path) -> set[str]:
    """The descriptions of the teammates that are idle: all the ``Stop`` hook names one by."""
    description: dict[str, str] = {}  # teammate -> its description
    working: dict[str, str] = {}  # teammate -> when it was last given work
    try:
        lines = path.read_bytes().splitlines()
    except OSError:
        return set()
    for line in lines:
        if not any(mark in line for mark in _MARKS):
            continue
        try:
            entry = json.loads(line)
        except ValueError:  # a half-written last line
            continue
        if entry.get("type") == "assistant":
            for call in content_blocks(entry):
                args = call.get("input") or {}
                if call.get("name") == "Agent" and args.get("name"):
                    description[args["name"]] = args.get("description", "")
                    working[args["name"]] = entry["timestamp"]
                elif call.get("name") == "SendMessage" and args.get("to") in description:
                    working[args["to"]] = entry["timestamp"]
        elif entry.get("type") == "user" and isinstance(text := entry["message"]["content"], str):
            for match in _NOTICE.finditer(text):
                notice, _ = _decode(text, match.end())
                # A notice can be delivered after a message sent later than it.
                if notice.get("idleReason") and notice["timestamp"] > working.get(notice["from"], ""):
                    working.pop(notice["from"], None)
    return set(description.values()) - {description[name] for name in working}
