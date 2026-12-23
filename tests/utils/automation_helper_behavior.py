"""The auto-stream-inbox agent with no model: a ``MockDriver`` behavior (``MOCK_BEHAVIOR``).

It does what the skill tells a real agent to, with the skill's own ``auto_stream_inbox_ctl.py`` run as this
session: docked at an automation page it reads the form, explains, and proposes; asked from a message to
automate it, it builds the automation. Only the thinking is scripted. A classification run and every other turn
answer as in :mod:`tests.utils.classifier_run_behavior`; the prompt step of an automation answers ``Drafted.``
"""

from __future__ import annotations

import asyncio
import json
import os
import re

from flow_sdk.stream_inbox.classification import review_app
from tests.utils.classifier_run_behavior import classifier_run, run_ctl

CTL = review_app().parents[1] / "auto-stream-inbox" / "scripts" / "auto_stream_inbox_ctl.py"
_ASKED = re.compile(r"Use the auto-stream-inbox skill to automate messages like (\S+) in.*?with messages like it:\n(.*?)\n\n", re.S)
#: How long it thinks before it acts: long enough for a person, or a test, to see it at work.
WORK_SECONDS = 1.5
_ARCHIVE = {"id": "archive", "ref": "archive-conversation"}
_REPLY = "Draft a reply that offers two free times next week from the calendar. Leave it as a draft; do not send it."


def _steps(*wanted: str) -> dict:
    """A ``then`` of the ready-made steps named: ``reply`` (a prompt) and ``archive``."""
    prompt = {"subkind": "agent", "exe_data": {"agent": "prompt-runner", "prompt": _REPLY}}
    return {"steps": [{"id": "reply", "ref": "reply"} if name == "reply" else _ARCHIVE for name in wanted],
            **({"ops": {"reply": prompt}} if "reply" in wanted else {})}


class _Agent:
    def __init__(self, turn) -> None:
        self.turn = turn

    async def ctl(self, *args: str) -> dict:
        scope = json.dumps([{"type": "agentic_process", "id": self.turn.process.id}])
        return await run_ctl(self.turn, CTL, *args, env={**os.environ, "FLOWPAD_EXECUTION_SCOPE": scope})

    async def with_file(self, verb: str, fields: dict, *args: str) -> dict:
        path = self.turn.write(self.turn.output_dir / f"{verb}.json", json.dumps(fields))
        return await self.ctl(verb, str(path), *args)


async def agent(turn) -> str:
    me = _Agent(turn)
    if "automation_form" in (getattr(turn.process, "context_data", None) or {}):
        return await _beside_the_form(me, turn.prompt.lower())
    if asked := _ASKED.search(turn.prompt):
        return await _automate(me, asked[1], asked[2].lower())
    if "stream-inbox-classifier" in turn.prompt:
        return await classifier_run(turn)
    return "Drafted."


async def _beside_the_form(me: _Agent, asked: str) -> str:
    me.turn.say("I'll read the form first.")
    page = await me.ctl("form")
    if "save" in asked:
        refused = await me.with_file("create", page["form"], "--message", page.get("message") or "none")
        return "Press Save, at the bottom of the form. I can only fill it in." if not refused["ok"] else "I saved it."
    if "fail" in asked:
        failed = next(run for run in page["last_runs"] if run["status"] == "failed")
        run = (await me.ctl("run", failed["id"]))["run"]
        await me.with_file("propose", {"then": _steps("reply")})
        return f"It failed because: {run.get('error')}\n\nThe form now drafts the reply with a prompt instead. Press Save to keep it."
    wanted = [name for name in ("reply", "archive") if name in asked]
    if wanted:
        me.turn.say("The tag is right, and new messages like this get it too.")
        for count in range(1, len(wanted) + 1):  # one step at a time: the form fills in as it works
            put = await me.with_file("propose", {"then": _steps(*wanted[:count])})
            await asyncio.sleep(WORK_SECONDS)
        if not put["ok"]:
            return f"I could not put it in the form: {put['error']}"
        return "It's in the form. The draft waits for you; nothing is sent.\n\nPress Save to turn it on, or tell me what to change."
    unsaved = " It is not saved yet." if page["unsaved"] else ""
    return f"It catches messages tagged {', '.join(page['form']['message_tags'])}.{unsaved}"


async def _automate(me: _Agent, message: str, asked: str) -> str:
    tags = (await me.ctl("ground", message))["message_tags"]
    await asyncio.sleep(WORK_SECONDS)
    made = await me.with_file("create", {
        "name": f"{', '.join(tag.split('.')[-1] for tag in tags)} → reply", "message_tags": tags,
        "then": _steps(*[name for name in ("reply", "archive") if name in asked] or ["archive"])}, "--message", message)
    return "The automation is on." if made["ok"] else f"I could not make it: {made['error']}"
