# A source whose fetch is a process (`provider: agent`)

> **Ground rules (inline by design):** evidence never events · read before you
> poke · never widen a wait · never destroy the user's data · credentials are
> the user's step.

Every other driver reaches its provider over HTTP with a credential. This one
spawns a harness worker and lets it use the connectors the person has **already
authorised** — which is what makes a source possible for a system we have no
first-class integration with. Gmail and Slack are read this way today — the
same driver, selected by `config.connector`, each with its own contract pair
(`email_analyzer`/`email_sender`, `slack_analyzer`/`slack_sender`); Calendar
and Drive are the same shape with a different prompt.

`modes/connect.md` still drives the gates, and `scripts/source_ctl.py` still
creates the row. Load this file for what is true here and nowhere else.


## FlowCall integration

For finite processing of a source page, use the [FlowCall block recipe](../../../../docs/Getting%20Started/FlowCall.md). Keep paging, cursors, source sessions and provider effects in their existing owners; a successful admission or empty page is not proof that a full source sync completed.

## 1. The worker reads; the engine saves

```python
outcome = await sync_source(source, now=datetime.now(timezone.utc), trigger="pull")
outcome.created            # what the worker's batch brought, like any source
```

The worker writes what it read to its run's batch (`batch.json`) and stops; the
driver's `fetch` returns those messages as its page, and the engine places them.
A worker never runs `flow record create source_item`: a run the engine stops
must save nothing, and its counts must be real.

## 2. The limits are the manifest's, and neither is yours to widen

The agent driver's `data_driver.json` declares `limits` — 120s for one read or
one send, two of each at once across every agent source — and the engine
enforces them (`flow_sdk/ingest/read_run.py`). A read past its limit is stopped
(`read_stopped`, transient: the next check reads again) and its worker process is
ended. A stuck worker is a problem to diagnose in `modes/debug.md`; raising the
limit to make a run pass hides it.

## 3. The harness is a pre-flight, not a hope

```python
from flow_sdk.builtin.agentic_process.launch_health import ensure_launchable

problem = await ensure_launchable("claude")   # None means it can run
```

Bounded, never raises, reads the same discovery SSOT the driver does. A missing
or logged-out harness parks the source on `config_error`, which reads like a
broken mailbox and is not one — so check it while choosing the transport, in
`references/mapping.md`, rather than discovering it on the first poll.

## Driving a process yourself

Rarely needed — the driver owns the fetch. When a task genuinely calls for it
(authoring a source that activates processes, or testing one): build the process
with `load_flowpad_assistant=True`, which is what mounts this skill tree — there
is no "load skill" call — `prompt()` it, and `exit()` in a `finally`, because a
leaked worker outlives its caller and holds its slot.

**`prompt()` returning is not the turn finishing, and `wait()` is the wrong
cure.** `wait()` blocks for a TERMINAL worker status, which a conversational
process never reaches — it finishes the turn and sits ready for the next one, so
waiting on it burns the whole budget and reports nothing. Poll for the OUTCOME
instead: the artifact the run declared.

```python
produced = await Artifact.get_all({"generated_by": str(process.typeid)})
source = await Entity.get_by_typeid(TypeId(produced[0].target_type_id))
```

`tests/long_tests/test_gmail_agent_source.py` is the worked example;
`tests/long_tests/test_slack_agent_source.py` is its Slack twin.

<!-- flowpad:capsule identity
version: 1
data:
  id: f924b41d-1212-4832-b88e-ac38c8c278fd
flowpad:endcapsule identity -->
