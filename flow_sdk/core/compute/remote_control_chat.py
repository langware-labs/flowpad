"""The Remote control conversation: the owner talking to the Flowpad Assistant on this machine from afar.

It is the assistant chat the person has at the machine; the only difference is where the messages come from. Each
message runs one turn of ONE reused headless assistant session, and everything said -- the owner's words and the
assistant's -- is written into ONE local conversation on the ``remote_control`` channel, so it is visible in this
machine's Stream Inbox.

A turn belongs to the machine, not to the connection: once started it runs to its end whether or not the socket
that carried the message is still there and whether or not the window is still open. :meth:`RemoteControlChat.status`
says what a returning phone needs: is the assistant working, the last answer, and a question still waiting.

The session outlives its turn. An assistant that left work in the background (a build, a watcher) ends its turn and
later starts one BY ITSELF to report the result: nobody sent that turn, so nobody waits on it. The chat therefore
follows the session after ``done`` for as long as its worker lives (:func:`follow_session`), and what the session
says then is told and written to the Stream Inbox as any answer is, marked ``late``. A new message takes the session over.

None of that state is kept in memory alone: after an app restart it is read back from the conversation and the
session (:func:`restore_from_machine`).

The assistant asks no permission per tool here (a headless turn runs unattended); the only thing it asks is a
question (``AskUserQuestion``), which ends the turn with ``pending_question`` set. The next message answers it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from flow_sdk.builtin.conversation_channel import REMOTE_CONTROL

logger = logging.getLogger(__name__)

ASSISTANT_NAME = "Flowpad Assistant"
FROM_PHONE = "from phone"
#: The one conversation of the channel on this machine.
CONVERSATION_SOURCE_ID = "this-machine"

TEXT, QUESTION, DONE, ERROR = "text", "question", "done", "error"

BUSY = "the assistant is still working on the last message"
#: The assistant's first line, said once: when the machine opens and its conversation is still empty.
GREETING = "You are connected to {machine}. What do you need?"

#: One event of a turn: ``{kind, text, options?}``; the last is ``done`` (``ok``, ``text``) or ``error``.
Event = dict[str, Any]
TurnRunner = Callable[[str], AsyncIterator[Event]]
Poster = Callable[[str, str], Awaitable[None]]
Listener = Callable[[Event], Awaitable[None]]
#: What a chat that just started reads back: ``{last_answer, pending_question, follow}``; ``follow`` is the late
#: events of a session that is still working, or None.
Restorer = Callable[[], Awaitable[dict]]
#: True while nothing was said in the conversation yet.
Unspoken = Callable[[], Awaitable[bool]]

#: How often the transcript of a working session is read for what it wrote (the transcript is a file; nothing
#: announces a new line). Not a budget: following ends when the session's worker is gone, however long that takes.
FOLLOW_SECONDS = 0.5


class Busy(Exception):
    """A turn is running: one message at a time."""


# ── the Stream Inbox conversation ───────────────────────────────────────────────


_local_user: str | None = None


async def _someone() -> str:
    """The local user's typeid: the same for the life of the process, so asked for once."""
    global _local_user  # noqa: PLW0603
    if _local_user is None:
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

        _local_user = (await get_or_create_local_user()).typeid
    return _local_user


async def find_conversation():
    """The Remote control conversation when this machine has one; a lookup, nothing is written."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    return await Conversation.get_one({"channel": REMOTE_CONTROL.name, "channel_source_id": CONVERSATION_SOURCE_ID})


async def conversation():
    """This machine's one Remote control conversation -- found, or written."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    found = await find_conversation()
    if found is not None:
        return found
    conv = Conversation(title=REMOTE_CONTROL.title)
    conv.channel = REMOTE_CONTROL.name
    conv.channel_source_id = CONVERSATION_SOURCE_ID
    return await conv.save(await _someone())


async def nothing_said_yet() -> bool:
    """True when this machine's Remote control conversation holds no message (or was never written)."""
    conv = await find_conversation()
    # The row's own count answers without loading the messages; a count of none is checked against them.
    return conv is None or not (getattr(conv, "message_count", 0) or await conv.messages())


async def owner_name() -> str:
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    return str((await User.current_sender_participant()).get("name") or "") or "Me"


async def post_to_stream_inbox(sender_name: str, text: str) -> None:
    """Write one message into the Remote control conversation under ``sender_name`` and raise its arrival."""
    from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
    from flow_sdk.notifications import notify_message_arrival  # noqa: PLC0415
    from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

    conv = await conversation()
    added = await handle_add_message(
        {"conversation_id": conv.id, "text": text, "sender_name": sender_name}, await _someone()
    )
    message_id = (added.data or {}).get("id") if isinstance(added, ApiSuccessResponse) else None
    if message_id:
        await notify_message_arrival(conv.id, message_id, sender_name=sender_name, text=text)
    else:
        logger.warning("remote control: a message could not be written to the Stream Inbox conversation")


# ── the assistant's turn ─────────────────────────────────────────────────


async def _found_assistant_process(target_typeid: str):
    """The assistant session behind the conversation when there is one (the newest healthy); nothing is written."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.session_status import is_session_error  # noqa: PLC0415
    from flow_sdk.config import flowpad_assistant_project_root  # noqa: PLC0415

    workdir = str(flowpad_assistant_project_root())
    rows = await AgenticProcess.local_rows({"target_typeid_str": target_typeid})
    healthy = [
        p
        for p in rows
        if not is_session_error(str(getattr(p, "status", ""))) and getattr(p, "workdir", None) == workdir
    ]
    healthy.sort(key=lambda p: str(getattr(p, "created_date", "") or ""), reverse=True)
    return healthy[0] if healthy else None


async def _assistant_process(target_typeid: str):
    """The one headless assistant session behind the conversation: the newest healthy one, else a new one."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.config import flowpad_assistant_project_root  # noqa: PLC0415
    from flow_sdk.core.capabilities.registry import resolve_builtin_worker_type  # noqa: PLC0415

    workdir = str(flowpad_assistant_project_root())
    ap = await _found_assistant_process(target_typeid)
    if ap is not None:
        if ap.visible is not False or ap.pty_mode is not False:  # a turn routes on pty_mode: keep it headless
            ap.visible = False
            ap.pty_mode = False
            await ap.save()
        return ap
    return await AgenticProcess(
        worker_type=await resolve_builtin_worker_type(),
        workdir=workdir,
        target_typeid_str=target_typeid,
        cli_config={"permission_mode": "bypassPermissions"},
        pty_mode=False,
        visible=False,
        load_flowpad_assistant=True,
    ).save()


def question_of(pending: Any) -> Optional[Event]:
    """The ``question`` event for a session's pending user input (``AskUserQuestion``), or None."""
    if not isinstance(pending, dict):
        return None
    tool_input = pending.get("input") if isinstance(pending.get("input"), dict) else {}
    questions = tool_input.get("questions")
    first = questions[0] if isinstance(questions, list) and questions and isinstance(questions[0], dict) else {}
    text = str(first.get("question") or tool_input.get("question") or "").strip()
    if not text:
        text = "The assistant is waiting for your answer."
    options = [
        str(option.get("label") if isinstance(option, dict) else option)
        for option in (first.get("options") or [])
        if (option.get("label") if isinstance(option, dict) else option)
    ]
    return {"kind": QUESTION, "text": text, "options": options}


# ── what the session wrote ───────────────────────────────────────────────

#: Per session (process id): how many transcript entries were already told. ONE reader, one index: a turn and the
#: follow after it read from here, so nothing the session writes is told twice or skipped between them.
_TOLD: dict[str, int] = {}
#: Turns in flight, held so a turn nobody waits on any more is not collected mid-run.
_RUNS: set[asyncio.Task] = set()
#: Per session: the transcript file's ``(mtime, size)`` when it was last read to its end. A file that did not move
#: holds nothing new, so it is not parsed again (a parked session is asked twice a second, for hours).
_READ: dict[str, tuple[int, int]] = {}


def _transcript_stamp(ap) -> tuple[int, int] | None:
    from flow_sdk.builtin.agent_serve import _transcript_file  # noqa: PLC0415

    try:
        path = _transcript_file(ap)[0]
        stat = path.stat() if path is not None else None
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size) if stat is not None else None


def assistant_texts(entries: list) -> list[tuple[int, str]]:
    """``(index, text)`` of every message the assistant wrote among transcript ``entries``."""
    out = []
    for index, entry in enumerate(entries):
        kind = getattr(getattr(entry, "kind", None), "value", getattr(entry, "kind", ""))
        text = str(getattr(entry, "text", "") or "").strip()
        if kind == "assistant_message" and text:
            out.append((index, text))
    return out


def told_through(texts: list[tuple[int, str]], total: int, last_answer: str | None) -> int:
    """Where reading a session's transcript resumes after a restart: just past the entry that holds the last answer
    the Stream Inbox has, so what the session wrote while the app was down is still told. With no such entry -- no answer
    yet, or one the transcript does not hold -- everything already there counts as told (``total``)."""
    wanted = (last_answer or "").strip()
    if wanted:
        for index, text in reversed(texts):
            if text == wanted:
                return index + 1
    return total


def _untold(ap) -> AsyncIterator[str]:
    """What the session wrote since it was last read, one message at a time. A message counts as told the moment
    it is handed over, so a reader that stops in the middle leaves the rest for the next one."""
    from flow_sdk.builtin.agent_serve import transcript_entries  # noqa: PLC0415

    async def read() -> AsyncIterator[str]:
        pid = str(ap.id)
        stamp = _transcript_stamp(ap)
        if stamp is not None and _READ.get(pid) == stamp and pid in _TOLD:
            return
        entries = transcript_entries(ap)
        told = min(_TOLD.get(pid, len(entries)), len(entries))
        for index, text in assistant_texts(entries):
            if index < told:
                continue
            _TOLD[pid] = index + 1
            yield text
        _TOLD[pid] = max(_TOLD.get(pid, 0), len(entries))
        if stamp is not None:
            _READ[pid] = stamp  # read to its end: a reader that stopped in the middle never gets here

    return read()


async def session_live(ap) -> bool:
    """Whether the session's worker still lives: in a turn, parked on background work it will report on, or --
    after an app restart -- still running as the process the row names. A worker that only waits for its
    session's title has nothing more to say."""
    from flow_sdk.builtin.agentic_process import (
        AgenticProcess,  # noqa: PLC0415
        worker_identity,  # noqa: PLC0415
    )
    from flow_sdk.builtin.agentic_process import agentic_process as ap_module  # noqa: PLC0415

    pid = str(ap.id)
    if ap_module.prompt_worker_finishing(pid):
        return False
    if pid in ap_module._PROMPT_ADMISSIONS or pid in ap_module._PROMPT_WORKERS:
        return True
    fresh = await AgenticProcess.get_by_id(ap.id) or ap
    return worker_identity.alive(getattr(fresh, "worker_proc", None))


async def follow_session(ap) -> AsyncIterator[Event]:
    """What a session says after its turn, for as long as its worker lives; ends when the worker is gone.

    Liveness is read BEFORE the transcript, so the last thing a worker wrote before it went is still read."""
    while True:
        live = await session_live(ap)
        async for text in _untold(ap):
            yield {"kind": TEXT, "text": text}
        if not live:
            return
        await asyncio.sleep(FOLLOW_SECONDS)


async def assistant_turn(text: str) -> AsyncIterator[Event]:
    """Run one turn of the Flowpad Assistant on this machine and yield what it says. ``done`` ends the TURN; what
    the session says after it (the report of background work it left running) follows, until its worker is gone."""
    from flow_sdk.builtin.agent_serve import Turn, TurnEngine, transcript_entries  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

    conv = await conversation()
    ap = await _assistant_process(str(conv.typeid))
    if str(ap.id) not in _TOLD:
        _TOLD[str(ap.id)] = len(transcript_entries(ap))
    turn = Turn(session=str(ap.typeid), key=uuid.uuid4().hex, body=text, name="Remote control")
    # The turn is not this reader's to end: a reader that goes away leaves it running.
    run = asyncio.ensure_future(TurnEngine().run(turn, process=ap))
    _RUNS.add(run)
    run.add_done_callback(_RUNS.discard)
    said = False
    while True:
        over = run.done()  # read before the transcript: what the turn wrote last is still read
        async for told in _untold(ap):
            said = True
            yield {"kind": TEXT, "text": told}
        if over:
            break
        await asyncio.wait({run}, timeout=FOLLOW_SECONDS)
    answer = run.result()
    # The hook that records a question writes to the stored row: read it again, not the copy the turn held.
    fresh = await AgenticProcess.get_by_id(ap.id) or ap
    question = question_of(fresh.pending_user_input())
    if question is not None:
        yield question
    ok = bool(answer and answer.ok) or question is not None
    yield {
        "kind": DONE,
        "ok": ok,
        # A reply the transcript did not show as a message is still the answer.
        "text": "" if said or answer is None else (answer.text or ""),
        "detail": "" if ok else ((answer.detail if answer else "") or "The turn did not finish."),
    }
    async for event in follow_session(fresh):
        yield event


async def restore_from_machine() -> dict:
    """What a chat that just started (the app restarted) reads back from the conversation and the session."""
    from flow_sdk.builtin.agent_serve import transcript_entries  # noqa: PLC0415

    conv = await find_conversation()
    if conv is None:
        return {}
    answers = [m for m in await conv.messages() if getattr(m, "sender_name", None) == ASSISTANT_NAME]
    last_answer = str(getattr(answers[-1], "text", "") or "") if answers else None
    ap = await _found_assistant_process(str(conv.typeid))
    if ap is None:
        return {"last_answer": last_answer}
    asked = question_of(ap.pending_user_input())
    pending = {"text": asked["text"], "options": asked["options"]} if asked else None
    # The Stream Inbox line of a question is the question, not an answer.
    if pending and last_answer and last_answer.startswith(pending["text"]):
        last_answer = str(getattr(answers[-2], "text", "") or "") if len(answers) > 1 else None
    follow = None
    if await session_live(ap):
        entries = transcript_entries(ap)
        _TOLD.setdefault(str(ap.id), told_through(assistant_texts(entries), len(entries), last_answer))
        follow = follow_session(ap)
    return {"last_answer": last_answer, "pending_question": pending, "follow": follow}


# ── one message at a time, whoever is listening ─────────────────────────


class RemoteControlChat:
    """Runs the conversation's turns. ``run_turn`` and ``post`` are the assistant and the Stream Inbox; a caller that has
    neither (a test of the transport) passes its own. ``restore`` reads the state back after a restart; a chat
    given its own ``run_turn`` has none unless it passes one."""

    def __init__(
        self,
        run_turn: TurnRunner | None = None,
        post: Poster | None = None,
        restore: Restorer | None = None,
        unspoken: Unspoken | None = None,
    ) -> None:
        self._restore = restore or (restore_from_machine if run_turn is None else None)
        #: A chat given its own Stream Inbox says no first line unless it also says how to tell the Stream Inbox is empty.
        self._unspoken = unspoken or (nothing_said_yet if post is None else None)
        self._run_turn = run_turn or assistant_turn
        self._post = post or post_to_stream_inbox
        #: The reader of the session: a turn, then whatever the session says after it.
        self._task: asyncio.Task | None = None
        #: True from a message until its turn's ``done``: one message at a time.
        self._answering = False
        self.last_answer: str | None = None
        self.pending_question: Event | None = None

    @property
    def running(self) -> bool:
        """The assistant is working: in a turn, or after it on work it left running."""
        return self._task is not None and not self._task.done()

    def status(self) -> dict:
        return {"running": self.running, "last_answer": self.last_answer, "pending_question": self.pending_question}

    async def current_status(self, listener: Listener | None = None) -> dict:
        """:meth:`status`, read back from the machine the first time (the app may have restarted). A session
        found still working is followed from here on; ``listener`` hears what it says."""
        restore, self._restore = self._restore, None
        if restore is not None:
            try:
                found = await restore()
            except Exception as e:  # noqa: BLE001 — a status is still owed; what could not be read is not known
                logger.warning("remote control: the chat's state could not be read back: %s", e)
                found = {}
            self.last_answer = self.last_answer or found.get("last_answer")
            self.pending_question = self.pending_question or found.get("pending_question")
            follow = found.get("follow")
            if follow is not None and not self.running:
                self._task = asyncio.get_running_loop().create_task(
                    self._follow(follow, listener), name="remote-control-follow"
                )
        return self.status()

    def start(self, text: str, listener: Listener | None = None) -> "asyncio.Future[dict]":
        """Start the turn for ``text`` and answer its result-to-be (``{ok, answer, detail, pending_question}``).
        The turn is not the caller's to cancel: it runs to its end. Raises :class:`Busy` while a turn is running;
        a session only followed after its turn takes the message."""
        if self._answering:
            raise Busy(BUSY)
        loop = asyncio.get_running_loop()
        result: asyncio.Future[dict] = loop.create_future()
        self._answering = True
        self._restore = None  # a chat that is talking has its state
        self._task = loop.create_task(self._turn(text, listener, result, self._task), name="remote-control-turn")
        return result

    async def _tell(self, listener: Listener | None, event: Event) -> None:
        if listener is None:
            return
        try:
            await listener(event)
        except Exception as e:  # noqa: BLE001 — nobody listening is not the turn's problem
            logger.debug("remote control: an event was not delivered: %s", e)

    async def _say(self, sender: str, text: str) -> None:
        try:
            await self._post(sender, text)
        except Exception as e:  # noqa: BLE001 — the Stream Inbox copy must not end the turn
            logger.warning("remote control: could not write to the Stream Inbox conversation: %s", e)

    async def greet(self, machine: str, listener: Listener | None = None) -> bool:
        """The assistant's first line, when the machine opens: said once, into a conversation nothing was said in
        yet, and told to ``listener`` like any other line. True when it was said. Never raises."""
        try:
            if self._unspoken is None or self.running or not await self._unspoken():
                return False
        except Exception as e:  # noqa: BLE001 — a first line is a courtesy; opening the machine stands
            logger.warning("remote control: the conversation could not be read for a first line: %s", e)
            return False
        text = GREETING.format(machine=machine)
        await self._say(ASSISTANT_NAME, text)
        await self._tell(listener, {"kind": TEXT, "text": text})
        return True

    async def _late(self, listener: Listener | None, event: Event) -> None:
        """Something the session said after its turn: an answer like any other, written and told."""
        text = str(event.get("text") or "")
        if not text:
            return
        self.last_answer = text
        await self._say(ASSISTANT_NAME, text)
        await self._tell(listener, {**event, "late": True})

    async def _follow(self, events: AsyncIterator[Event], listener: Listener | None) -> None:
        try:
            async for event in events:
                if event.get("kind") == TEXT:
                    # Told whole even when a new message takes the session over meanwhile.
                    await asyncio.shield(self._late(listener, event))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — following is best effort; the transcript still holds it
            logger.warning("remote control: following the session stopped: %s", e)

    async def _turn(
        self, text: str, listener: Listener | None, result: "asyncio.Future[dict]", before: asyncio.Task | None
    ) -> None:
        if before is not None and not before.done():  # the session was only being followed: this message takes it
            before.cancel()
            await asyncio.gather(before, return_exceptions=True)
        self.pending_question = None
        said: list[str] = []
        ok, detail = False, ""

        def answered() -> None:
            self._answering = False
            if result.done():
                return
            answer = "\n\n".join(part for part in said if part)
            self.last_answer = answer or (None if ok else detail) or self.last_answer
            result.set_result({"ok": ok, "answer": answer, "detail": detail, "pending_question": self.pending_question})

        try:
            await self._say(f"{await _owner()} · {FROM_PHONE}", text)
            events = self._run_turn(text).__aiter__()
            async for event in events:
                kind = event.get("kind")
                if kind == TEXT:
                    said.append(str(event.get("text") or ""))
                    await self._say(ASSISTANT_NAME, said[-1])
                elif kind == QUESTION:
                    self.pending_question = {
                        "text": str(event.get("text") or ""), "options": list(event.get("options") or [])
                    }  # fmt: skip
                    options = self.pending_question["options"]
                    asked = self.pending_question["text"] + (f" ({' / '.join(options)})" if options else "")
                    await self._say(ASSISTANT_NAME, asked)
                elif kind == DONE:
                    ok, detail = bool(event.get("ok")), str(event.get("detail") or "")
                    if event.get("text"):
                        said.append(str(event["text"]))
                        await self._say(ASSISTANT_NAME, said[-1])
                await self._tell(listener, event)
                if kind == DONE:
                    answered()
                    await self._follow(events, listener)  # the turn is over; the session may not be
                    return
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — a turn that broke is told, never raised into the transport
            logger.warning("remote control: the assistant's turn failed: %s", e)
            detail = f"{type(e).__name__}: {e}"
            await self._tell(listener, {"kind": ERROR, "text": detail})
        finally:
            answered()


async def _owner() -> str:
    try:
        return await owner_name()
    except Exception:  # noqa: BLE001 — a name for the Stream Inbox line; never a reason to refuse the message
        return "Me"


_chat: RemoteControlChat | None = None


def chat() -> RemoteControlChat:
    """This process's one Remote control chat."""
    global _chat  # noqa: PLW0603
    if _chat is None:
        _chat = RemoteControlChat()
    return _chat
