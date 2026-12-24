"""Steer: an admin's message into the process of the agent working one ticket, with a status back and never its words.

Steers come to this machine one way only: the agent's serve loop PULLS the ones the hub holds for it (:func:`pull`).
Nothing is pushed to the machine and no route here takes a steer's words, so a local process cannot write an admin turn:
the hub alone adds to the queue, after checking that the caller holds ``admin`` on the agent or is the desk's internal
agent, and writes the steer message into the ticket's team conversation. :func:`steer` runs one ``TurnAuthor.ADMIN``
turn in the ticket's session (the process is started when none exists) through the same gate and settling as a
message's turn (``agent_serve.before_turn`` / ``after_turn``), and sends the turn's text to the ticket only when the
agent's reply mode says so (:func:`flow_sdk.builtin.agent_serve.may_speak`); otherwise the text goes to the team as a
draft and the status is ``held``. On a ticket whose assistant is disabled no turn runs at all, and the status is ``held``
too. The outcome carries a status; the text is never returned.
"""

from __future__ import annotations

import logging
import time

from flow_sdk.builtin import agent_serve as serve
from flow_sdk.schema.data_spec.steer_run_spec import SteerOutcome, SteerRun, SteerStatus

logger = logging.getLogger(__name__)

#: How much of a refusal's reason a steer may carry back: a status line, never an agent's answer.
_DETAIL_MAX = 200


def _short(text: object) -> str:
    return " ".join(str(text or "").split())[:_DETAIL_MAX]


async def pull(agent, deployment, source, driver) -> None:
    """Run the steers the hub holds for *agent* on its channel *source* and report how each went. One whose ticket is
    busy stays queued."""
    for item in await driver.queued_steers(source):
        run = SteerRun(agent_id=str(agent.id), **{k: item.get(k) for k in ("conversation_id", "message_id", "text")})
        outcome = await steer(run, agent, deployment, source)
        if outcome.status is not SteerStatus.BUSY:
            await driver.report_steer(source, run.message_id, outcome.status.value)


async def steer(run: SteerRun, agent, deployment, source) -> SteerOutcome:
    """Run one admin turn for the ticket's agent on its *deployment*, answering on *source*."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    engine = serve.TurnEngine(agent, deployment)
    session = str(TypeId(type=EntityType.CONVERSATION.value, id=run.conversation_id))

    attended = await serve.attendance_of(source, run.conversation_id)
    if attended and await serve.silenced_on(source, run.conversation_id):
        await serve.note_attendance(await engine.find_process(session), attended)
        return SteerOutcome(status=SteerStatus.HELD, detail="the assistant is disabled on this ticket")
    if not await serve.before_turn(engine, await engine.find_process(session), attended):
        return SteerOutcome(status=SteerStatus.CAPPED, detail=serve.CAP_REACHED)
    began = time.time()
    outcome = await engine.run(
        serve.Turn(
            session=session,
            key=run.message_id,
            body=serve.steer_body(run.text),
            name=f"{agent.name} · steer",
            author=serve.TurnAuthor.ADMIN,
        )
    )
    if getattr(outcome, "busy", False):
        return SteerOutcome(status=SteerStatus.BUSY, detail="another turn holds the ticket's session")
    # A failed steer is not held for a redelivery as a message is: its status goes back on the steer message.
    await serve.after_turn(engine, session, outcome, attended)
    if not outcome.ok:
        return SteerOutcome(status=SteerStatus.FAILED, detail=_short(outcome.detail))
    if not getattr(outcome, "ran", True):
        return SteerOutcome(status=SteerStatus.RAN, detail="already run: answered from the turn record")
    # Decided after the turn, right before the send: a person may have picked the ticket up while it ran.
    if serve.agent_said_since(run.conversation_id, began):
        return SteerOutcome(status=SteerStatus.RAN)
    if not outcome.text:
        return SteerOutcome(status=SteerStatus.RAN)
    driver = DataDriver.loaded(str(source.provider))
    if not await serve.may_speak(agent, source, run.conversation_id):
        # A person handles the ticket: the reply goes to the team as a draft, never to the customer.
        try:
            await driver.hand_to_team(source, run.conversation_id, outcome.text)
        except Exception as e:  # noqa: BLE001 — a refused hand-over is a status, not a crash
            logger.warning("steer: the turn ran but its reply did not reach the team: %s", e)
            return SteerOutcome(
                status=SteerStatus.FAILED, detail=f"the turn ran; its reply did not reach the team: {_short(e)}"
            )
        return SteerOutcome(status=SteerStatus.HELD, detail="a person handles this ticket; the reply went to the team")
    try:
        await driver.send(source, thread_key=run.conversation_id, to=run.conversation_id, text=outcome.text)
    except Exception as e:  # noqa: BLE001 — a refused send is a status, not a crash
        logger.warning("steer: the turn ran but its reply was not sent: %s", e)
        return SteerOutcome(status=SteerStatus.FAILED, detail=f"the turn ran; sending its reply failed: {_short(e)}")
    return SteerOutcome(status=SteerStatus.RAN)
