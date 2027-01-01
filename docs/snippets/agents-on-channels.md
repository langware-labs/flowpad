---
id: d99de331-350d-410a-8198-79f961cf4761
version: 1
---
# An agent on a channel — snippets

How to put an agent on a messaging channel and answer people there, using WhatsApp as the
channel. Two ways to "run" it: **the app runs it** (the source is the agent's, the backend answers
every allowed message — nothing of yours stays running), or **your process runs the loop** (plain
Python over the same SDK, for a worker or a policy of your own). Both need Flowpad running on the
machine and an LLM source the harness can spend (Settings → LLM, or the `lm_keys` route).
§4 puts an agent on a phone line the same way. Everything below is run as written by `tests/unit/test_agents_on_channels_snippets.py` against the
WhatsApp double; both variants are also proven in Docker by
`tests/long_tests/test_whatsapp_agent_in_docker.py` — a clean container, the snippet alone, a real model turn.

## 1. The credential, once

A channel's secrets are a **credential** the driver declares (a `credential` entry of its manifest's `dependencies`),
never config. Declared once per machine (or per project), values in the vault; nothing lands in a
file a project shares.

```python
from flow_sdk.builtin.credential_service import save_credential

await save_credential(
    scope="user",
    store="vault",  # this computer keeps its values in the vault
    manifest={"name": "whatsapp",
              "setup": "Meta app → WhatsApp → API Setup: the token; App settings → Basic: the app secret. "
                       "Store them with `flow credentials set whatsapp FLOW_WHATSAPP_TOKEN=… FLOW_WHATSAPP_SECRET=…`.",
              "vars": {"FLOW_WHATSAPP_TOKEN": {"secret": True, "required": True},
                       "FLOW_WHATSAPP_SECRET": {"secret": True, "required": True}}},
    values={"FLOW_WHATSAPP_TOKEN": WHATSAPP_TOKEN, "FLOW_WHATSAPP_SECRET": WHATSAPP_APP_SECRET},
)
```

## 2. Variant A — the app answers

The agent owns the source; it is answered from wherever the agent is **deployed**. Owning a
channel places the agent nowhere — run it on this machine (`agent.run_locally()`, the **This
computer** switch on the project's Deployments page). That deployment is a **process** the app starts and keeps
running (`flow_sdk/builtin/agent_loop.py`): its loop drains every channel it answers — one durable
position per source, so a restart resumes after the last answer — turns each message from an
allowed sender into a turn in that conversation's process, and sends the answer back on the
channel. Nothing of yours keeps running.

The loop never asks the provider itself — it reads what the app's ingest lands, so an agent answers
at its channel's pace: a webhook channel (WhatsApp) at once; a pull channel whose driver declares a
fast lane (Telegram, the agent mailbox, the help desk: every 5 s) on that lane, which the loop holds
while it serves, as a person viewing the conversation does; any other pull channel (Gmail, Slack,
RSS) when its interval next polls it (`poll_interval_seconds`, 5 minutes unless set). A parked or
disabled source is not polled at all.

```python
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.data_driver import DataDriver

agent = Agent(name="support-bot",
              system_prompt="You answer WhatsApp messages for Acme support. One short paragraph.")
await agent.save()
await agent.run_locally()                      # a process on this machine runs its loop and answers

whatsapp = await DataDriver.get("whatsapp")
source = whatsapp.create_source(
    whatsapp.create_config(phone_number_id=PHONE_NUMBER_ID, verify_token=VERIFY_TOKEN),
    name="Acme support line",
    owner=agent,                               # the agent's stream inbox; the agent answers
    allowed_senders=[CUSTOMER],        # who may drive it — empty admits nobody
)
await source.save()
verdict = await source.verify()                # ACTIVE once the token works
```

For direct provider delivery, point Meta's webhook at
`https://<this instance>/api/v1/data_source/webhook/whatsapp` with the same `VERIFY_TOKEN`.
For hub delivery, complete the [account claim and callback setup](channel-webhook-routing.md)
instead; that guide also covers user/group claims, source-ID delivery and group admission.
`verify()` alone does not establish or prove inbound delivery. The thread is at
`/dock/agent/<agent id>/stream_inbox`.

Delivery routing and answering placement are separate. Set the source's `answer_place` to
one deployment's ID to select its answerer, and route delivery to the machine holding that
source. With no `answer_place`, each running deployment holding the source may answer.
Configure the private sender allowlist on the answering machine; it is not shared source config.

## 3. Variant B — your process runs the loop

The same agent and channel, but the loop is yours: a script that stays up, spawns the agent's
worker per chat, and replies — the same turn engine the app's loop uses, driven by your code. `workflow(name)` makes the position durable — a restart resumes
after the last reply.

```python
from flow_sdk.blocks import StreamInbox, workflow
from flow_sdk.builtin.agent import Agent

agent = Agent(name="support-bot-b",
              system_prompt="You answer WhatsApp messages for Acme support. One short paragraph.")
await agent.save()

async with workflow("whatsapp-support"):
    box = StreamInbox(PHONE_NUMBER_ID, provider="whatsapp", owner=agent,
                      verify_token=VERIFY_TOKEN, senders=[CUSTOMER])
    async with agent.process_messages():
        async for m in box.listen():
            out = await agent.process_message(m)              # one session per chat
            await m.reply(out.text)  # send → record → ack
```

`box.listen()` polls the source through the poller's slot and drains what landed in ingest order;
`m.reply` sends through the channel in the channel's own shape and acks only after the send is
recorded. `senders` is the loop's allowlist: the loop acks (never answers) anyone else.

To choose which of the agent's channels to listen to, or to route some messages to another agent
or to one session per customer, see `agent-deployment.md` §6 — the same loop over
`support.channel("whatsapp")` and `answer(engine, m, session=...)`, with every gate kept.

## 4. A phone agent

The same shape on a phone line — every channel is: a source the agent owns, saved, verified. The
`voice_phone` driver carries the line on Twilio and the voice on OpenAI GPT-Live over SIP; no audio
passes through Flowpad, only the call's control channel. The voice talks and listens; every answer is
the agent's, said as the agent wrote it. Its four keys (`OPENAI_API_KEY`,
`OPENAI_WEBHOOK_SECRET`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`) come from the project's secrets or
the environment, never config.

```python
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.data_driver import DataDriver

agent = Agent(name="front-desk", system_prompt="You answer Acme's phone. Be brief.")
await agent.save()

phone = await DataDriver.get("voice_phone")          # Twilio → OpenAI GPT-Live over SIP
line = phone.create_source(
    phone.create_config(number="+14155550100", project="proj_acme"),
    name="Acme front desk",
    owner=agent,                                     # the agent answers every call on it
    allowed_senders=["+972501234567"],               # who may call, and be called; kept on this machine
)
await line.save()
(await line.verify())["ready"]                       # keys set, number on the Twilio account

await agent.run_locally()                            # each call is a Conversation, live
call = await line.start(to="+972501234567", body="Confirm tomorrow's delivery window.")
call.address                                         # ["+972501234567"]: who it is with
```

A call — one the agent places (`line.start`) or one made to the number — is one **Conversation**:
the note that placed it, every sentence either side said, and its end (`ended_at` once the line is
down), with `address` naming who it is with. While it is live `call.send("…")` speaks into it; after, a
send places a new call — a new Conversation. Point Twilio's voice
webhook for the number and the OpenAI project's webhook (event `live.transport.incoming`) at
`https://<this instance>/api/v1/data_source/webhook/voice_phone`; both are taken only with their
signature, and a caller not on `allowed_senders` is refused before anything is said. The agent calls only
the people on that list too: anybody else is refused before a phone rings, unless the line is an open
dialer (`open_dialer=True` in its config, "The agent may call anyone" in the form).

The agent hangs up when the caller says goodbye, or when it has nothing left to do on the call: every call turn
names the command, `flow conversation close <conversation> ["last words"]` (`call.close("…")` in Python). The last
words are said, whoever is talking finishes, and the line closes. An open call has the same as a **Hang up** button.

## 5. How to use it

- Text the business number from an allowed phone; the answer arrives in that chat.
- Watch the conversation in the agent's stream inbox; a reply typed there goes out as the agent.
- Change who may talk to it: `POST /api/v1/graph/agent/<id>/configure_mailbox {"allowed_senders": [...]}`
  (variant A), or the `senders=` list (variant B).
