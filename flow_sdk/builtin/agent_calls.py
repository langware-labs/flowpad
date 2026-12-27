"""An agent on a live call — the voice counterpart of :func:`agent_serve.answer`.

A channel message is answered by one turn and one reply. A call is a conversation in real time,
so its shape differs, but it lands in exactly the same places:

* **Every sentence is a message.** What the caller said (``heard``) and what the voice said
  (``said``) go through the one ingestion chokepoint as ``VoiceTurnData`` and are projected into the
  call's own thread — one conversation per call, start to end — which reads in the stream inbox like
  any chat, on any voice channel.
* **The agent is the brain.** When the voice asks (``delegate``), what was said since it last asked runs as an
  ordinary :class:`~flow_sdk.builtin.agent_serve.Turn` in that conversation's session — the same process and
  memory that answers the caller on every other channel — and the answer is handed back to be spoken.
* **Visible while it happens.** The call opens with a marker message, "Call with <caller>" (so its
  conversation exists, titled, before anyone speaks) and closes with one that says how it went; a caller
  mid-sentence is announced as ``voice.call.partial``; the agent's own turn is the conversation's process, which the conversation view already follows live.

Which transport carried the audio — a phone line, a browser, a sound file — is the source's
business (its ``accept``); nothing below knows it.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from flow_sdk.contacts.identity import shown_name
from flow_sdk.sources.protocols import Calling, actions_of
from flow_sdk.sources.values.call import CallEvent, IncomingCall
from flow_sdk.sources.voice import VOICE

logger = logging.getLogger(__name__)

#: The live calls on this process: call id → the task holding it and its session once accepted.
_CALLS: dict[str, dict[str, Any]] = {}
_SEQ = itertools.count(1)

CALL_ENDED = "Call ended"
CALL_FAILED = "The call could not be answered"


def call_started(call: IncomingCall) -> str:
    """The call's opening line — the thread's title, so the stream inbox says who the call was with."""
    return f"Call with {call.caller_name or call.caller}"


async def retitle_calls(keys) -> None:
    """The calls with somebody known by one of ``keys`` (``contacts.identity``) are titled by the name they are known
    by now, unless a person named the conversation."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415
    from flow_sdk.contacts.talks import conversations_with  # noqa: PLC0415

    names: dict[tuple, str] = {}
    for found in await conversations_with(keys, channel=VOICE):
        if len(found.participants) != 1:
            continue
        line = (found.participants[0].address, found.participants[0].name or "")
        names[line] = title = names.get(line) or f"Call with {await _who(*line)}"
        if title == found.title:
            continue
        async with Conversation.held(str(found.id)) as conversation:
            thread = await MessageThread.get_one({"conversation_id": str(found.id)})
            if conversation is None or thread is None or not thread.title or conversation.title != thread.title:
                continue
            thread.title = thread.name = conversation.title = title
            await thread.save(notify=False)
            await conversation.save()


def answers_live(source) -> bool:
    """Whether *source*'s channel is one people talk to live (a ``Calling`` driver)."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = DataDriver.loaded(str(getattr(source, "provider", "") or ""))
    return driver is not None and issubclass(driver.cls, Calling)


def active_calls() -> dict[str, dict[str, Any]]:
    """Call id → ``{source_id, caller, conversation_id}`` for every call on the line here."""
    return {k: {n: v.get(n) for n in ("source_id", "caller", "conversation_id")} for k, v in _CALLS.items()}


def voice_instructions(agent, who: str, *, brief: str = "") -> str:
    """What the voice is told: it speaks for the agent and knows nothing on its own. Laid out as the voice
    model's own guide asks. *who* is on the line; *brief*: what a call we placed is for. How a call ends is worded
    so that it hands every goodbye over: told only to delegate one, it answered some itself and the line stayed open."""
    name = str(getattr(agent, "name", "") or "the agent")
    placed = f"\n\nYou placed this call. Its purpose: {brief}" if brief else ""
    return f"""You are the voice of {name}, on a live call with {who or 'a caller'}. Speak briefly and naturally, in the caller's language. You are an AI assistant.{placed}

Backchannel policy: Stay quiet while the caller speaks; at most a short word when they pause mid-thought.

Interruption policy: When the caller starts to speak, stop and listen.

Delegation policy:
Backend tools: the agent {name} itself. It knows the caller's data and does all the work. You know nothing yourself.
Delegate to the backend when: the caller asks a question, asks for something to be done, or tells you something to act on. Do this even when you think you know the answer, simple sums included.
Ending the call: you cannot hang up, only the backend can. When the caller says goodbye or asks to hang up, always delegate to the backend first, then say one short goodbye in their language while it hangs up. A goodbye without delegating leaves the caller stuck on the line.
Do not delegate when: the caller only greets you, thanks you, or asks you to repeat what you just said.
Delegate to the backend before giving an answer that depends on backend work. Do not guess the result while waiting.
The backend's answer is final: tell the caller every fact, name and number as given, even when it looks odd or wrong to you. Never correct, complete or replace it."""


#: What an agent runs to hang up (``Conversation.close``), and its allow rule.
CLOSE = "flow conversation close"
MAY_CLOSE = f"Bash({CLOSE}:*)"


def turn_body(call: IncomingCall, said: list[str], *, conversation: str = "") -> str:
    """What was said since the voice last asked, as the agent's turn: the answer is for speaking. *conversation*: the
    call's, on a line the agent can hang up."""
    talk, ending = "\n".join(said), ""
    if conversation:
        ending = (
            f"\n\nIf the caller said goodbye or asked to hang up, do only this: run `{CLOSE} {conversation}`, once. The "
            "voice has said goodbye already, and the line closes by itself once nobody is talking. To end the call "
            f'yourself, give it your last words: `{CLOSE} {conversation} "<last words>"`.'
        )
    return (
        f"[Live voice call with {call.caller_name or call.caller}] Said on the call since your last answer, as it was "
        f"heard (words may be misheard):\n{talk}\n\n"
        f"Answer the caller in one to three short sentences that can be spoken aloud — no markdown, no lists.{ending}"
    )


async def engine_for(source):
    """The engine of the agent that answers *source*'s calls on this machine, or ``None`` when nothing here does."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
    from flow_sdk.builtin.agent_serve import TurnEngine, answers_here  # noqa: PLC0415
    from flow_sdk.builtin.deployment_process import in_standby  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import owner_of  # noqa: PLC0415

    owner = await owner_of(source)
    agent = await Agent.get_by_id(owner.id) if owner is not None and owner.type == EntityType.AGENT.value else None
    if agent is None:
        logger.warning("[voice] calls on %s: the source is not an agent's — nobody answers", source.id)
        return None
    deployment = await agent.local_deployment()
    if not await answers_here(source, deployment):
        logger.info("[voice] calls on %s are answered elsewhere", source.id)
        return None
    if in_standby(str(deployment.id)):
        logger.info("[voice] calls on %s: the agent's code is being changed, nobody answers", source.id)
        return None
    return TurnEngine(agent, deployment)


async def ring(source, call: IncomingCall) -> bool:
    """A call reached *source*: answer it on this machine, in the background. ``False`` when nothing here answers it."""
    engine = await engine_for(source)
    if engine is None:
        return False
    answer(engine, source, call)
    return True


async def start(source, offer: Mapping[str, Any]) -> "tuple[dict, Optional[IncomingCall]]":
    """Start a call on *source* from our side: what its starter needs back (an SDP answer, a dial), and the
    call when it is on the line now. Whether an agent answers here is settled before the provider is asked
    for a call. ``ValueError`` / ``SourceError`` say why there is none."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    if not answers_live(source):
        raise ValueError(f"{source.provider} takes no calls")
    engine = await engine_for(source)
    if engine is None:
        raise ValueError("nothing on this machine answers this source's calls")
    who = await _who(str(offer.get("caller") or ""), str(offer.get("caller_name") or ""))
    live_source = await DataDriver.loaded(source.provider).open(source)
    async with live_source:
        started, call = await live_source.start_call(offer, instructions=voice_instructions(engine.agent, who))
    if call is not None:
        answer(engine, source, call)
    return started, call


def answer(engine, source, call: IncomingCall) -> None:
    """Hold *call* in the background. A call already held is left alone: a provider may deliver one ring twice."""
    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

    if call.call_id in _CALLS:
        return
    _CALLS[call.call_id] = {"source_id": str(source.id), "caller": call.caller}
    _CALLS[call.call_id]["task"] = create_detached_task(
        answer_call(engine, source, call), name=f"voice-call:{call.call_id}"
    )


async def hangup(call_id: str) -> bool:
    entry = _CALLS.get(call_id)
    session = entry.get("session") if entry else None
    if session is None:
        return False
    await session.hangup()
    return True


async def _who(caller: str, given: str = "") -> str:
    """Who is on the line: the name the user knows them by, else ``given`` (the line's own name for them), else their
    number."""
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender  # noqa: PLC0415

    return await shown_name(MessageSender.external(VOICE, caller), given) or caller


async def answer_call(engine, source, call: IncomingCall) -> Optional[str]:
    """Hold one call to its end. Answers the conversation it was placed in, or ``None`` when refused."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = DataDriver.loaded(source.provider)
    live_source = await driver.open(source)
    entry = _CALLS.setdefault(call.call_id, {"source_id": str(source.id), "caller": call.caller})
    try:
        # The source's session spans the call: what it holds the call with is released when the call ends.
        async with live_source:
            return await _hold(engine, driver, live_source, source, call, entry)
    except Exception:  # noqa: BLE001 — a call that breaks is logged; the line is released
        logger.exception("[voice] call %s on %s failed", call.call_id, source.id)
        if not entry.get("conversation_id"):
            return None  # it never opened: somebody we do not talk to leaves no conversation
        return await _line_down(driver, source, call, CALL_ENDED if entry.get("session") else CALL_FAILED)
    finally:
        _CALLS.pop(call.call_id, None)


async def _hold(engine, driver, live_source, source, call: IncomingCall, entry: dict) -> Optional[str]:
    from flow_sdk.builtin.agent_serve import Turn, admits, call_refusal  # noqa: PLC0415
    from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    if source.status != SourceStatus.ACTIVE.value:
        why = f"the line is {source.status}"
    elif call.conversation:  # we placed it, by the rule it was dialled under
        why = call_refusal(source, call.caller)
    else:
        why = "" if admits(source, call.caller) else "the caller is not allowed"
    if why:
        logger.info("[voice] call %s on %s refused: %s", call.call_id, source.id, why)
        await live_source.reject(call)
        return None
    await ensure_identity(source, driver)
    who = await _who(call.caller, call.caller_name)
    # Named so to the agent and in the title. The sentences keep the line's own name: a message shows its sender's.
    known = call.model_copy(update={"caller_name": who})
    opening = CallEvent(kind="said", text=call_started(known), item_id="start")
    if await SourceItem.find_existing(str(source.id), sentence_item(source, driver, call, opening).origin) is not None:
        logger.info("[voice] call %s on %s: rang again after it was over", call.call_id, source.id)
        return None
    conversation = await record(driver, source, call, opening)
    entry["conversation_id"] = conversation
    session = await live_source.accept(call, instructions=voice_instructions(engine.agent, who, brief=call.brief))
    entry["session"] = session
    turn_session = (
        str(TypeId(type=EntityType.CONVERSATION.value, id=conversation)) if conversation else f"call-{call.call_id}"
    )
    #: The conversation the agent can end: this call's, on a line with somebody to hang up on.
    ends = conversation if any(a.ends for a in actions_of(driver.cls)) else None
    #: What was said since the voice last asked the agent.
    talk: list[str] = []
    asking: set = set()
    async for event in session.events():
        if event.kind in ("heard", "said"):
            talk.append(f"{'Caller' if event.kind == 'heard' else 'Voice'}: {event.text}")
            await record(driver, source, call, event)
        elif event.kind == "partial":
            announce_partial(source, call, conversation, event.text)
        elif event.kind == "delegate":
            # Beside the stream, not in it: the caller keeps being heard while the agent works.
            turn = Turn(
                session=turn_session,
                key=f"{call.call_id}:{event.ask_id or next(_SEQ)}",
                body=turn_body(known, talk, conversation=ends or ""),
                tools=(MAY_CLOSE,) if ends else (),
                name=" · ".join(p for p in (engine.agent.name, source.channel or source.provider, call.caller) if p)
                or None,
            )
            talk = []
            asking.add(asyncio.get_running_loop().create_task(_delegate(engine, session, turn, event.ask_id)))
        elif event.kind == "ended":
            break
    await _line_down(driver, source, call, CALL_ENDED)
    if asking:  # what was asked is still done, though nobody is on the line for the answer
        await asyncio.gather(*asking, return_exceptions=True)
    return conversation


async def _line_down(driver, source, call: IncomingCall, text: str) -> Optional[str]:
    """The call is over: *text* is its last message, and its conversation is ended."""
    from flow_sdk.stream_inbox.projection import end_conversation  # noqa: PLC0415

    conversation = await record(driver, source, call, CallEvent(kind="said", text=text, item_id="end"))
    await end_conversation(conversation or "")
    return conversation


async def _delegate(engine, session, turn, ask_id: str) -> None:
    """One request the voice handed the agent: its turn, and the answer handed back to be spoken."""
    try:
        outcome = await engine.run(turn)
        answer = outcome.text if outcome.ok and outcome.text else ""
    except Exception:  # noqa: BLE001 — the caller hears that it failed, not silence
        logger.exception("[voice] delegated turn %s failed", turn.key)
        answer = ""
    await session.resolve(ask_id, answer or "Sorry, I could not get an answer to that.")


async def record(driver, source, call: IncomingCall, event: CallEvent) -> Optional[str]:
    """One sentence as a message in the call's thread; answers the conversation id it was placed in."""
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
    from flow_sdk.sources.values.event import DataSourceEvent, EventKind  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import conversation_of  # noqa: PLC0415

    item = sentence_item(source, driver, call, event)
    result = await driver.ingest_events(
        source, [DataSourceEvent(id=item.origin.key, kind=EventKind.UPSERT, origin=item.origin, item=item)]
    )
    ids = [i for i in result.get("ids") or [] if i]
    row = await SourceItem.get_by_id(ids[0]) if ids else None
    return await conversation_of(row, source=source) if row is not None else None


def sentence_item(source, driver, call: IncomingCall, event: CallEvent):
    """A call sentence as the contract's item: the call's own thread, keyed by the call and the sentence."""
    from flow_sdk.sources.values.call import VoiceTurnData  # noqa: PLC0415
    from flow_sdk.sources.values.items import FileItem, MessageItem  # noqa: PLC0415
    from flow_sdk.sources.voice import person_profile, sentence_origin, thread_origin  # noqa: PLC0415

    kind = str(getattr(driver.cls, "origin_kind", "") or driver.provider)
    account = self_address(source, driver)
    ours = event.kind == "said"
    address = account if ours else call.caller
    name = str(getattr(source, "name", "") or "") if ours else (call.caller_name or call.caller)
    sentence = f"{call.call_id}:{event.item_id or f's{next(_SEQ)}'}"
    attachments = ()
    if event.audio is not None:
        attachments = (
            FileItem(origin=sentence_origin(kind, account, call.caller, f"{sentence}:audio"), data=event.audio),
        )
    return MessageItem(
        origin=sentence_origin(kind, account, call.caller, sentence),
        data=VoiceTurnData(
            text=event.text,
            call_id=call.call_id,
            conversation=thread_origin(kind, account, call.caller, call.conversation_key),
            sender=person_profile(kind, account, address, name),
            recipients=(person_profile(kind, account, call.caller),) if ours else (),
            sent_at=event.began_at or datetime.now(timezone.utc),
            attachments=attachments,
        ),
    )


def self_address(source, driver) -> str:
    """The address this voice source answers at — its identity config value."""
    key = str(getattr(driver.cls, "identity_config_key", "") or "")
    return str((source.config or {}).get(key) or getattr(source, "account_key", "") or source.id).strip()


async def ensure_identity(source, driver) -> None:
    """The line's own address is one of the source's identities before its first sentence: the agent's
    sentences are signed with it, and must read as the agent's, never a stranger's."""
    from flow_sdk.stream_inbox.projection import is_self_address  # noqa: PLC0415

    address = self_address(source, driver)
    if address and not is_self_address(source, address):
        source.account_identities = [*(getattr(source, "account_identities", None) or []), address]
        if not getattr(source, "account_key", ""):
            source.account_key = address
        await source.save_runtime()


def announce_partial(source, call: IncomingCall, conversation: Optional[str], text: str) -> None:
    """The caller mid-sentence — a transient, never stored; the finished sentence arrives as a message."""
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    if not conversation:
        return
    emit_tag(
        "voice.call.partial",
        target_of("conversation", conversation),
        {"conversation_id": conversation, "call_id": call.call_id, "text": text[-500:]},
        ctx={"scope": [target_of("data_source", str(source.id))]},
    )


def _reset_for_tests() -> None:
    _CALLS.clear()


__all__ = [
    "CALL_ENDED",
    "CALL_FAILED",
    "active_calls",
    "announce_partial",
    "answer",
    "answer_call",
    "answers_live",
    "call_started",
    "engine_for",
    "hangup",
    "record",
    "retitle_calls",
    "ring",
    "sentence_item",
    "start",
    "turn_body",
    "voice_instructions",
]
