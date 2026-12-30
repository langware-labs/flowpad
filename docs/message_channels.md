---
id: bee2877e-98f8-4772-8ee7-2e260fb46043
title: Message channels
tags:
- message_channels
- message_channels.contract
- message_channels.capabilities
- message_channels.suite
- message_channels.kinds
description: The contract every message channel implements, and how it is enforced.
---
# Message channels

> Statements by the owner. Do not edit without the owner's approval.

```statements
tag: message_channels.contract
statements:
  - text: A message channel is a data driver whose source extends one base class, MessageChannel; every member the system calls on a channel is declared on that class or on a protocol the channel names as a base.
    basis: proposed
    issues:
      - No driver names a protocol as a base; all are matched by method shape (flow_sdk/sources/families.py MessageSource, flow_sdk/sources/protocols.py).
    about:
      - flow_sdk/sources/families.py
      - flow_sdk/sources/protocols.py
  - text: A channel states what it can do in one capabilities value, every field filled, with no defaults.
    basis: proposed
    issues:
      - MessageSource flags default silently (flow_sdk/sources/families.py:83); echoes_sends=True is inherited by telegram, whatsapp and the three Flow relays, whose own sends never come back.
  - text: A driver whose capabilities value is missing a field, or that declares a capability without the methods it requires (or the reverse), does not load.
    basis: proposed
    issues:
      - check_family (flow_sdk/ingest/driver_registry.py:140) checks only Messaging and message_for.
    about:
      - flow_sdk/ingest/driver_registry.py
  - text: The system never tests a channel's name or probes for a member; it reads the capabilities value and calls declared members only.
    basis: proposed
    issues:
      - 'About 30 members are found with getattr, hasattr or type: ignore (flow_sdk/ingest/driver_runtime.py, flow_sdk/ingest/bus_sources.py, flow_sdk/builtin/agent_serve.py, flow_sdk/server/routes/data_source_webhook.py, flow_sdk/stream_inbox/catchup.py).'
requirements:
  - text: MessageChannel replaces MessageSource as the base, declaring every hook the system calls; each driver names its protocols as bases.
  - text: ChannelCapabilitiesSpec, a DataSpec with no defaults, is set on every channel class; the MessageSource flags that say the same thing are folded into it and removed.
  - text: check_family refuses a channel whose capabilities value is incomplete or disagrees with the protocols it implements.
  - text: 'Every getattr, hasattr and type: ignore lookup of a channel member in flow_sdk is replaced by the declared member or an isinstance on its protocol, and a unit test fails on a new one.'
```

```statements
tag: message_channels.capabilities
depends_on:
  - message_channels.contract
statements:
  - text: 'The capabilities value says: how messages arrive (poll, push, bus, none); history (none, forward, forward and backward); threads (native, quote, conversation, none) and whether one thread can be read alone; sending (new, reply, into a thread, most recipients, may open a conversation); people (none, recipients — an added person is copied on the next reply); files in and out; reactions in and out and how many per person; read marking; whether edits and deletes are seen; whether its own sends come back; permalink; verify; picker; calls; the account key.'
    basis: proposed
    issues:
      - No such value exists; the facts are spread over ClassVar flags, manifest keys and method presence.
  - text: A limit a channel has is declared there, never discovered as a runtime error.
    basis: proposed
    issues:
      - slack, teams, gmail, outlook, cloud_email and agentmail raise Unsupported on a single-thread read; agentmail refuses a second recipient; conversations refuses to open a conversation — all only at run time.
  - text: A file, emoji or message a channel cannot take is refused with the reason before anything is sent; nothing is dropped silently.
    basis: proposed
    issues:
      - http_chat, flow_conversation and task_manager drop reply files silently; the Flow relays drop an inbound item with no text.
  - text: An agent ends a conversation with one command, close. The channel declares what ending means there (a call is hung up); where it declares nothing, the conversation is marked ended and a later message reopens it.
    basis: proposed
  - text: A pull leaves unread at the provider what the account's owner has not read. A channel that cannot says so (keeps_unread), and each channel says whether it tells what the owner has read (read_state - none, as a message arrives, or later changes too).
    basis: proposed
    issues:
      - LinkedIn marks the chats it reads as read; so do WhatsApp Web and Telegram Web in a browser Flowpad does not drive (the person's own Chrome).
    about:
      - flow_sdk/sources/capabilities.py
      - flow_sdk/core/one_tab_cdp.py
requirements:
  - text: Each of the 21 shipped channels declares a truthful capabilities value.
  - text: A send the capabilities value rules out is refused by the runtime before the driver is called.
  - text: The drivers that drop files or items silently refuse or declare them instead.
```

```statements
tag: message_channels.suite
depends_on:
  - message_channels.capabilities
statements:
  - text: One shared behavior suite runs every channel against the channel's own fake server; the cases a channel must pass are chosen by its capabilities value.
    basis: proposed
    issues:
      - The conformance kit (flow_sdk/sources/testing/conformance.py) checks shapes only; behavior cases are slack's own tests. flow_slack, flow_telegram, flow_whatsapp, flow_conversation and http_chat do not run the kit; agent skips its messaging checks.
  - text: 'Every channel ships a fake server that implements one interface: post a message, post a reply to an old root, fail the next read, delete or edit a message, deliver a push.'
    basis: proposed
    issues:
      - No such interface exists; http_chat, the Flow relays, agent and task_manager ship stubs in tests/matrix.py.
  - text: 'The suite includes stress cases: a burst across passes, same-timestamp messages at a page edge, late replies, a failed read mid-pass, duplicate and out-of-order pushes, sends during ingest, files at the declared limits, many calls at once.'
    basis: proposed
    issues:
      - No shared stress case exists.
  - text: A channel that passes the suite works in Flowpad with no channel-specific change to the system.
    basis: proposed
    issues:
      - No test runs each channel from an arriving message to an agent's reply landing in the right thread.
requirements:
  - text: ChannelDouble (flow_sdk/sources/testing/double.py) is the fake-server interface; every channel's tests/matrix.py implements it.
  - text: channel_suite.py holds the behavior and stress cases, registered through the conformance kit's check registry and run by one test over every shipped channel.
  - text: 'One end-to-end case per channel: message in, conversation, agent reply, reply in the right thread.'
  - text: A live stress run on every channel that has a test place; one without is reported as not run.
```

```statements
tag: message_channels.kinds
depends_on:
  - message_channels.contract
statements:
  - text: Task events, the browser-agent connectors and the HTTP chat endpoint are message channels under the same contract, each with a truthful capabilities value.
    basis: proposed
    issues:
      - task_manager adds six flags no base declares; agent serves five connectors behind one static set of flags; http_chat is called through three hooks no contract names.
  - text: Voice channels are message channels whose capabilities value declares calls.
    basis: proposed
    issues:
      - replies=False while reply() works.
requirements:
  - text: The agent channel's capabilities are per connector.
  - text: Calling is checked by isinstance, and the manifest's calls key is read from the capabilities value.
```
