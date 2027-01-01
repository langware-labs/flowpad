---
id: 16d8e9fc-57ab-4cbb-8995-e5ea0bcf74e2
title: Event channels
tags:
- event_channels
- event_channels.contract
- event_channels.suite
description: The contract every calendar implements, and how it is enforced.
---
# Event channels

> Statements by the owner. Do not edit without the owner's approval.

```statements
tag: event_channels.contract
statements:
  - text: An event channel is one class that extends EventChannel. Everything the system asks a calendar for is declared there or on a protocol the class names.
    basis: proposed
    about:
      - flow_sdk/sources/families.py
      - flow_sdk/sources/protocols.py
  - text: What an event channel can do is its one `capabilities` value with every field stated. The loader refuses a class whose value and code disagree.
    basis: proposed
    about:
      - flow_sdk/sources/capabilities.py
      - flow_sdk/ingest/driver_registry.py
  - text: The system never looks up a calendar's member by name and never names a provider.
    basis: proposed
  - text: Every pass lists the whole window. A failed read raises, so an empty listing always means an empty calendar.
    basis: proposed
  - text: An entry keeps its identity when it is moved, renamed or answered.
    basis: proposed
  - text: An answer on a repeating meeting is for one occurrence or for the whole series.
    basis: proposed
    about:
      - flow_sdk/sources/protocols.py
      - flow_sdk/sources/account_calendar.py
```

```statements
tag: event_channels.suite
depends_on:
  - event_channels.contract
statements:
  - text: 'Every event channel ships a double of its provider with the one EventDouble interface and passes the shared event suite: the cases its capabilities choose.'
    basis: proposed
    about:
      - flow_sdk/sources/testing/double.py
      - flow_sdk/ingest/event_suite.py
  - text: 'An event channel works when a live run shows it: an invitation from somebody else arrives once, follows its changes, and our answer reaches the organizer.'
    basis: proposed
```
