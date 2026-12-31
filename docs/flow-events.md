---
id: 668e2408-1e99-4fd8-91dd-414aab27cc11
---

# FlowEvents — the unified event bus (delivery worklog)

> **This document is the delivery ledger.** The language rationale and the full
> design discussion live in [tags.md](tags.md); this file tracks WHAT is
> built, phase by phase, with a dated Log entry appended as each phase lands.
> Statuses: `☐ planned · ▶ in progress · ✅ done`.

**The decision (2026-07-19):** everything in the system becomes a standard
event on ONE bus, and **`FlowEvent` is the consolidating name** for the
envelope. Triggers, run events, WS messages, and the peripheral event-ish
systems all become emitters/subscribers of it.

## The envelope — `FlowEvent` (normative)

One shape, both SDKs — Python `flow_sdk/tags/envelope.py`, TS
`ts_sdk/src/tags/EventBus.ts` — pinned by the shared contract fixture
`tests/fixtures/flow_event_contract.json`.

| Field       | Type          | Rule |
|-------------|---------------|------|
| `id`        | uuid4         | minted at emit (standard minter); **never rewritten on relay** |
| `timestamp` | ISO-8601 UTC  | stamped by the emitter; ordering hint, not a guarantee |
| `tag`     | string        | free dot-separated ontological string — the bus never interprets it |
| `target`    | `type:id`     | what the event is about (colon form; non-entity subjects allowed) |
| `data`      | object        | payload; UI-originated events never carry user-entered values |
| `ctx.actor?`| target form   | who caused it (`user:<id>`, `agentic_process:<id>`, `system`, `hub`) |
| `ctx.scope` | list of targets | containment chain, innermost-first; delivery-authorization input |
| `ctx.origin`| `app · local_server · hub · sandbox` | which tier emitted — required; trust policy per tier |

**Laws** (unchanged from tags.md): (1) the bus matches tag + optional
target/scope filters, never meaning; (2) at-least-once, unordered across
tags, handlers idempotent; (3) handler isolation — emit never awaits
consumers; (4) no durability in the bus — persistence is a subscriber's job;
(5) event ≠ proof — gating consumers confirm against the store; (6) cross-tier
forwarding is by declared subscription only, never ambient.

**Naming:** `FlowEvent` = the standard envelope. `RunEvent` = the flow
*engine's* run-local envelope (renamed from the old `FlowEvent`) — engine
wiring, never on the bus. Module homes stay `flow_sdk/tags/` /
`ts_sdk/src/tags/` (the grep-able "anything named tag is the unified
system" rule stands). Anything still named `event`/`message`/`op` outside the
engine is legacy, scheduled for phase 8/10.

---

## Phase 0 — Claim the name  ✅

Rename the run-local envelope (`graph_workflow_manager/envelope.py`) `FlowEvent` →
`RunEvent`; define the standard `FlowEvent` in `flow_sdk/tags/envelope.py`;
rename TS `TagEvent` → `FlowEvent` (+ `TagCtx` → `FlowEventCtx`). Pure
vocabulary — zero behavior, zero wire change.

**Acceptance:** grep gates — no `FlowEvent` under `flow_sdk/graph_workflow_manager/`,
no `TagEvent` in ts_sdk/ui; all existing tests green.

### Log
- 2026-07-19 — shipped with phase 1 (one commit). Run-local envelope is
  `RunEvent`; standard `FlowEvent`/`FlowEventCtx` in `flow_sdk/tags/envelope.py`
  + TS rename. Both grep gates pass; flow suites green unchanged.

## Phase 1 — Bus core, both sides  ✅

Python `TagEventBus` (`flow_sdk/tags/bus.py`) — faithful port of the TS
core: `emit` (sync fire-and-forget, lazy envelope, zero-subscriber fast path
behind a bounded observation poke, default `origin='local_server'`), `on(pattern, handler, target?, scope?)`,
`deliver(event)` (relay entry — no re-mint), handler isolation for sync AND
async handlers. The `tag_msg` WS frame (`api/messages.py TagMessage`) with
backend→app forwarding for a declared allowlist
(`tags/ws_forward.py FORWARDED_TAG_PATTERNS`, starts `["graph_workflow.*"]`);
TS receiving bridge (`ts_sdk/src/tags/ws-bridge.ts`) feeds arriving frames
into the app bus via `EventBus.deliver` — same envelope, same id, origin
preserved. Contract tests pin matching semantics + the envelope JSON across
both languages via the shared golden fixture. Dev-only
`POST /api/v1/debug/emit_tag` proves the pipe end-to-end.

**Scope cut (deliberate):** app→backend forwarding is deferred — nothing needs
it yet (journeys write via REST); it lands with the first real app→backend
subscriber.

**Acceptance:** contract tests green in both languages; live drill — debug
emit on the backend arrives at an app-bus subscriber with the SAME event id
and `origin: "local_server"`.

### Log
- 2026-07-19 — shipped. Python bus (`tags/bus.py`) + `TagMessage` frame +
  `ws_forward` (allowlist `["graph_workflow.*"]`) armed at startup; TS `deliver()` +
  `ws-bridge` wired via `UiTagEmitter`. Contract fixture
  `tests/fixtures/flow_event_contract.json` parsed by BOTH suites (py 16,
  ts 17 tests). Live drill on flow-5: backend-minted id `bcff6c26…` observed
  verbatim on the app bus with `origin: local_server`. Scope cut as planned:
  app→backend forwarding deferred. Mini-analyzer regression complete.

## Phase 2 — Flow-boundary emitter  ✅

`GraphWorkflowManager` dual-publishes `graph_workflow.started / graph_workflow.waiting /
graph_workflow.done / graph_workflow.failed` (target = the flow entity, run/node detail in `data`) beside the
legacy `GraphWorkflowRunEventMessage`/`GraphWorkflowNodeStatusMessage`; terminal run outputs emit
`graph_workflow.output` instead of existing only as files. **Acceptance:**
`useJourneyManager` subscribes to the tags and deletes its post-advance REST
`refresh()` — the standing journal-WS-watch-gap symptom closes.

**Detail (planned 2026-07-22):**

*Emissions — explicit calls at the four lifecycle boundaries (NOT inside the
WS mirror helpers; boundary semantics ≠ status mirroring), via one helper
`_emit_flow_tag(run, subtag, data)` in `graph_workflow_manager/manager.py` that fills
`target = f"graph_workflow:{run.flow.flow_id}"` and
`ctx.scope = [f"graph_workflow_run:{run.id}", f"graph_workflow:{run.flow.flow_id}"]`
(innermost-first). `ctx.actor` stays None until phase 7 threads attribution.*

| site | tag | data |
|---|---|---|
| `_start_run` | `graph_workflow.started` | `{run_id}` |
| `_enter_guided_step` | `graph_workflow.waiting` | `{run_id, node_id, seq, status_line, present, await}` |
| guided release in `inject` (suspended branch) | `graph_workflow.step.done` | `{run_id, node_id, event}` |
| `_record_run_event(direction="output")` | `graph_workflow.output` | `{run_id, event, payload}` |
| `_finalize` | `graph_workflow.done` (complete) / `graph_workflow.failed` (tripped) | `{run_id, status, events, executions, error}` |

*Run-internal node statuses stay on the legacy `GraphWorkflowNodeStatusMessage` — they
are engine mirroring, not boundaries; they migrate in phase 8 if at all.
Import the bus lazily inside the helper (manager must not import-cycle);
emission is best-effort try/except like the broadcasts. `ws_forward`'s
`graph_workflow.*` allowlist already covers every row above — zero forwarding changes.*

*Consumer — `ui/src/journey/useJourneyManager.ts`: replace the post-advance
`.then(() => refresh())` chain with ONE standing bus subscription
`EventBus.on('graph_workflow.step.done', h, {target: 'graph_workflow:' + journeyId})`
whose handler calls `refresh()` — law 5 kept honest: the event says *check
now*, the journal fetch stays the proof. Because the event reaches EVERY tab
via `tag_msg` (not just watch-holders), the journal-WS-watch gap closes for
cross-tab journey progress too — the bug the workaround note in that file
documents.*

*Tests — extend `tests/unit/test_graph_workflow_manager.py` with a bus-capture fixture
(`event_bus.on('graph_workflow.*', collect)` + clear in teardown): a run emits
started→output→done with correct target/scope ordering; a guided park emits
`graph_workflow.waiting` and its release emits `graph_workflow.step.done`; a tripped run emits
`graph_workflow.failed`. UI: extend the journey vitest (or add one) faking a
`graph_workflow.step.done` deliver → `refresh` called once; advance no longer chains
refresh.*

*Live drill — flow-5: walk one step of the getting-started journey; observe
`[tags] delivered graph_workflow.step.done …` in the console and the tray advancing
WITHOUT the REST refresh chain; second browser tab advances in sync (the gap
closure made visible).*

### Log
- 2026-07-22 — shipped as planned. `_emit_flow_tag` + five boundary sites in
  `graph_workflow_manager/manager.py`; `useJourneyManager` post-advance `.then(refresh)`
  chain replaced by ONE `graph_workflow.step.done` subscription (target-filtered to the
  journey). 3 bus-capture tests added (44/44 with the tag suites). Live
  drill: clicked step 1 of getting-started → tray advanced event-driven;
  step 2 advanced via REST from OUTSIDE the browser and the tab still updated
  (console: `[tags] delivered graph_workflow.step.done` + the next `graph_workflow.waiting`) —
  the journal-WS-watch gap is closed, cross-tab included. No deviations.

## Phase 3 — Entity emitter  ✅

One chokepoint edit in `DBEntity.save`/`notify_updated`/`delete`: emit
`entity.created/updated/deleted`, target = `to_entity`, scope gains
`from_entity` — dual-published; the legacy `data_op_msg` invalidation is
untouched. Biggest coverage per line changed; what phases 4–5 subscribe to.

**Detail (planned 2026-07-22):**

*The chokepoints are already narrow: every entity write mints a
`DataOpMessage` that flows through exactly two funnels —
`DBEntity._notify_observers` (db_entity.py:140 — CREATE/UPDATE from `save`,
line 421/429) and `DBEntity.add_entity_op_notification` (line 434 — the
DELETE paths, 445/874). One adapter hooks both.*

- *Adapter `flow_sdk/db/entity.on_tag.py`* (the naming rule's deletable
  bridge): `emit_entity_tag(msg: DataOpMessage)` maps
  `OperationType.CREATE/UPDATE/DELETE` → `entity.created/updated/deleted`,
  `target` = colon form of `msg.to_entity`, `ctx.scope = [from_entity]` when
  set. **Lean data on purpose**: `data = {"entity_type", "id"}` only — never
  the serialized row (hot path; law 5 says subscribers fetch what they need;
  no payload values leak into the recorder later). Wired with one guarded
  call in each funnel (`try/except`, never fails a save).
- *Backend-side only*: `entity.*` is deliberately NOT added to
  `FORWARDED_TAG_PATTERNS` — forwarding every entity write would storm the
  WS; the app keeps `data_op_msg` until a frontend consumer wants the tag
  form (phase 8). The bus's zero-subscriber fast path keeps the emission
  ~free until phase 4 subscribes — it costs one dict poke, because `emit`
  records every tag name in a bounded observed map (cap 512, drop-oldest)
  before the fast path returns. Seeing names nobody subscribes to yet is the
  point: it feeds `/api/v1/debug/observed_tags` and the blessed-vs-anonymous
  diff in the tags gardening view. Timestamps are stored as epoch floats and
  only formatted on that read.
- *Cycle note (documented on the adapter)*: a subscriber that writes entities
  re-triggers `entity.updated` — subscribers must be idempotent and never
  unconditionally write their own trigger entity; the real storm guard is
  phase 4's trigger machinery.
- *Tests (`tests/unit/test_entity_tags.py`)*: save → `entity.created` with
  colon target; second save/update → `entity.updated`; delete →
  `entity.deleted`; `save(owner)` → scope carries the owner typeid; data is
  lean (no row fields). Regression: existing data_op WS behavior untouched.
- *Acceptance*: a backend bus subscription observes `entity.created` for a
  `UsageReport.save()` — the exact scenario phase 4's TAG trigger will
  subscribe to.

### Log
- 2026-07-22 — shipped, one deviation FOR the better: both planned funnels
  converge (every DataOpMessage site calls `add_entity_op_notification`), so
  the adapter hooks ONE funnel, zero double-emission. Adapter =
  `flow_sdk/db/entity_on_tag.py`; `save()` now stamps `from_entity = owner`
  on the notification so scope rides. Acceptance test green
  (UsageReport lifecycle → created/updated/deleted, lean data, owner scope);
  fs_store regression 599/599.

## Phase 4 — Triggers become subscriptions  ✅

`TriggerType.TAG {pattern, target?, scope?}` on the Trigger entity, firing
the existing action machinery + `on_trigger_fired` flow entry. Rides with a
confirm-against-store hook (law 5, generalized from journey `confirm`) and an
emit-storm guard. fsop/schedule/hook keep working; conceptually they demote to
emitters (`fs.*`, `time.*`, `hook.*`) behind the same subscription front.

**Detail (planned 2026-07-22):**

*Entity + registration (`flow_sdk/builtin/trigger.py`):*
- `TriggerType.TAG = "tag"` + three fields: `tag_pattern: str`,
  `tag_target: str|None`, `tag_scope: list[str]` (names prefixed to avoid
  colliding with the entity's own scope field). Validation on save: pattern
  non-empty, no bare `"*"` for enabled triggers (a firehose trigger is always
  a mistake — pointed error).
- Registration follows the schedule/fsop precedent: `_register_tag_subscription()`
  called from the same post-save seam (`_register_post_save` in
  `server/builtin_triggers.py` + trigger.py:499's create path) — subscribes
  `event_bus.on(pattern, handler, target=..., scope=...)`; unsubscribers held
  in a module registry keyed by trigger id so disable/delete/re-register
  replaces cleanly (the APScheduler `replace_existing` idiom). Boot: a
  startup sweep arms every enabled TAG trigger (same place fsop arms
  watchers).

*Fire path — reuse `_fire_schedule_job`'s shape, not a new pipeline:*
- New `_fire_tag_trigger(trigger_id, event: FlowEvent)`: counter/last_run
  update → **confirm hook** → flow activation (`on_trigger_fired`) → action
  dispatch via `get_action_handler` with `changes=[]` and the ENVELOPE riding
  a new optional `event=` kwarg (handlers that don't know it ignore it) →
  trigger-log entry embedding the envelope (phase-7 preview).
- **Confirm-against-store (law 5)**: optional `confirm: {type, filter}` on the
  trigger — when set, run the entity query and fire only on a match (the
  journey `confirm` generalized). Default: no confirm (the event's identity
  data is usually enough).
- **Storm guard (the bus has no budgets)**: per-trigger token bucket —
  `max_fires_per_minute` (default 30) tracked in-memory on the subscription;
  exceeding it drops fires and writes ONE `storm_suppressed` trigger-log
  entry per window (never silent). Also the structural cycle brake: a TAG
  trigger's own action emissions carry `ctx` untouched — a trigger whose
  actions re-emit its own pattern hits the bucket, not infinity.

*Flow entry:* nothing new — `on_trigger_fired(trigger_id)` already enters
every flow whose trigger node references the Trigger entity; a TAG trigger
is just a new fire source for the same id.

*Tests (`tests/unit/test_tag_triggers.py`):* register → emit matching tag
→ actions dispatch + counter bumps; target/scope filters gate; disable →
no fire; re-register replaces (no double-fire); storm guard trips at the cap
and logs once; confirm-gated trigger fires only when the store query matches;
`entity.created` on UsageReport fires a TAG trigger end-to-end (the phase-3
acceptance scenario completed).

*Live drill (flow-5):* create a TAG trigger `{pattern: "entity.created",
target: "usage_report:*"}` wired to a flow's trigger node; run the
daily-analysis backfill; the new flow starts from the report's creation event
— a flow triggered by another flow's output, with zero hand wiring.

*Deferred within phase 4:* fsop/schedule/hook demotion to emitters stays
conceptual (they keep working as-is); their `fs.*`/`time.*`/`hook.*` emission
adapters land in phase 6 with the other emitters.

### Log
- 2026-07-22 — shipped. `builtin/tag_triggers.py` (registry + fire path +
  storm guard + confirm), TriggerType.TAG + 5 fields, full create/update/
  delete lifecycle + boot sweep. Deviations: (a) fires for one trigger are
  SERIALIZED (per-trigger asyncio.Lock) — concurrent fires lost counter
  updates; (b) handlers do NOT yet receive the envelope kwarg (fixed
  signature) — it rides the trigger-log entry instead, until a handler needs
  it. **Bonus find:** the live drill exposed a latent GraphWorkflowManager race — a
  fresh run could be finalize-swept during `_start_run`'s awaits, before its
  entry event routed (journal showed run_end BEFORE the entry event). Fixed
  at the invariant: runs are BORN RESERVED (`_Run.pending = 1`, released by
  the entry path) + a regression test simulating the sweep at the worst
  window. Live drill green: daily-analysis report `entity.created` → TAG
  trigger → palette-drill run, complete with correct journal ordering — a
  flow chained off another flow's output, zero hand wiring. 53/53 + suites.

## Phase 5 — Flows subscribe directly  ✅

Graph-level `subscriptions:` block (or a pattern trigger-node variant): the
flow declares `{pattern, target?, scope?}`; entry passes through `inject`
(inheriting run budgets as the loop guard) with event-id dedup so at-least-once
can't double-start a run. Removes the one-Trigger-entity-per-source indirection.

**Detail (planned 2026-07-22):**

*Document (`graph_workflow_doc.py`)*: `GraphWorkflowDoc.subscriptions: list[GraphWorkflowSubscriptionDef]`
— `{id, pattern, target?, scope?, event?, node?}`. On a matching FlowEvent the
flow gets a FRESH run whose entry event is `event` (default: the bus tag
string), `data = {tag, target, data}` (the envelope's payload nested — a
function reads the full context), delivered to `node` directly when set, else
edge-routed from `$external`. `validate_graph`: non-empty/non-`*` pattern
(same pointed message as TAG triggers — reuse `validate_tag_trigger`),
`node` must exist.

*Manager*: per-flow arming — `_arm_subscriptions(loaded)` diffs on doc load
(`_flow_subs: dict[flow_id, list[unsub]]`; disabled flow → disarmed). Two
arming paths: a BOOT SWEEP (`arm_all_flow_subscriptions()`, called beside
`start_tag_triggers`) because flows load lazily, and a bus-dogfooding
re-arm — the manager itself subscribes `entity.updated` target
`graph_workflow:*` and reloads/re-arms that flow (graph edits arm without a
restart).

*Safety*:
- **Event-id dedup at entry**: bounded per-manager LRU of seen envelope ids
  (cap 1024) — at-least-once delivery can't double-start a run.
- **Self-loop brake**: an event whose `ctx.scope` contains this flow's own
  target (`graph_workflow:<id>` — every `graph_workflow.*` boundary emission carries it)
  never enters the same flow — a flow subscribing to its own boundary events
  would otherwise spawn runs forever. Cross-flow chaining stays legal.
- Run budgets (hops/processes/deadline) apply as-is; a per-subscription rate
  cap is DEFERRED (TAG triggers already offer capped subscription→flow).

*Tests*: subscription entry (pattern+target → run with mapped event/data);
direct-`node` delivery; dedup (same envelope delivered twice → one run);
self-loop brake (graph_workflow.done of workflow A never re-enters A; B chaining off A
works); re-arm on doc change; validation.

*Live drill (flow-5)*: palette-drill drops its Trigger-entity indirection —
graph gains `subscriptions: [{pattern: "entity.created", target:
"usage_report:*"}]`; daily backfill → palette-drill run starts from the
subscription; second identical deliver attempt deduped.

*UI*: none this phase (subscriptions are graph.json-authored; inspector
support later).

### Log
- 2026-07-22 — shipped, one addition BEYOND plan: the chaining test built a
  mutual A↔B ping-pong (fresh envelopes per hop defeat both id-dedup and the
  self-brake), so the deferred rate cap landed NOW —
  `config.max_entries_per_minute` (default 30) per flow, one warning per
  window, with a ping-pong regression test. Everything else as planned:
  GraphWorkflowSubscriptionDef (+ validation reusing validate_tag_trigger), arming
  on doc load + boot sweep + entity.updated re-arm (bus dogfooding),
  envelope-id LRU dedup, self-loop brake via ctx.scope. Live drill:
  palette-drill dropped its Trigger indirection for
  `subscriptions: [{pattern: entity.created, target: usage_report:*}]` —
  backfill report creation started the run with the mapped {tag, target,
  data} entry. 34/34 flow suite.

## Phase 6 — Remaining emitters  ✅

Worker status tick → `agent.status` (target = the AgenticProcess); hub bridge
`_dispatch_event` re-emits with `origin: hub` + preserved `actor`; compute-node
liveness → `node.*`; UI completes tag + `openDock` chokepoint coverage. Each an
adapter file per the naming rule (`<family>_on_tag.py`).

**Detail (planned 2026-07-22):**
- `agent.status` — emitted from the change-gated seam in
  `_emit_status_report` (agentic_process.py): lean data
  `{worker_status, process_status, busy}`, target `agentic_process:<id>`;
  the full report keeps riding its legacy watcher-scoped channel.
- Hub relay — `hub_bridge._dispatch_event` publishes **`hub.entity.<op>`**
  with `origin: "hub"`. This separate family keeps local write triggers from
  firing on hub changes. For `child_created`, `child_updated` and
  `child_deleted`, the target is the child in `from_entity`. The parent in
  `to_entity` supplies `parent_type` and `parent_id`. A child deletion carries
  null data. The bridge uses the envelope for its ID. A listener watching both
  a page and its graph may receive `update` and `child_updated` for one write.
  Match one operation or deduplicate before starting a turn.
- `node.connected/disconnected/…` — emitted from `auth_state.
  set_connection_status` (the ONE funnel every hub-connection transition
  already flows through), target = the local ComputeNode; the wider
  three-mechanism liveness unification stays future work.
- UI coverage — already at need (clicks / route-loaded / sandbox signals via
  `UiTagEmitter`); broader `data-tag` tagging is CONTENT work, deferred.

### Log
- 2026-07-22 — shipped as planned: agent.status (change-gated seam, lean
  data), hub.entity.<op> relay (own family + origin:hub + actor when
  carried), node.<transition> from the set_connection_status funnel
  (target = get_local ComputeNode). Live drill was three phases dogfooding:
  a TAG trigger `{pattern: agent.status}` fired 4× during a palette-drill
  agent turn — worker ticks → bus → phase-4 trigger, end to end. 2 unit
  tests (node transitions, hub relay); agent.status covered by the drill.

## Phase 7 — Journals speak FlowEvent  ✅

RunJournal event rows embed the full standard envelope (id, actor, scope);
trigger-log + JourneyJournal likewise; `row.json.source` aligns with `ctx`
(gains actor + event id) — training-data provenance and the event system share
one vocabulary.

**Detail (planned 2026-07-22):** the honest slice is PROVENANCE ALIGNMENT —
run-internal RunEvents are engine wiring, not bus envelopes, so they don't
grow scope/origin; they gain the two identity fields that make records
traceable:
- `RunEvent.id` (minted) + `RunEvent.actor` — and when a run is ENTERED from
  a bus envelope (subscription entry / tag-trigger fire), the envelope's
  `id` and `ctx.actor` are PRESERVED onto the entry RunEvent (never
  re-minted — the relay law at the flow door). `inject` gains
  `envelope: FlowEvent | None`.
- Journal `event` rows carry `event_id` (+ `actor` when present); run
  input/output records inherit both via model_dump.
- `_Run.actor` = the entry event's actor; `row.json.source` gains
  `actor` + `event_id` — training examples finally answer "who caused this"
  and link to the exact envelope.
- Trigger-log already embeds the envelope (phase 4). JourneyJournal advance
  is REST-driven (no envelope at that door) — unchanged, noted.

### Log
- 2026-07-22 — shipped as planned: RunEvent.id (minted) + .actor; inject
  gains `envelope=` and PRESERVES the bus envelope's id/actor at the flow
  door (relay law); journal event rows carry event_id (+ actor); _Run.actor
  stamps row.json.source with actor + event_id. Test: subscription entry
  from an actor-carrying envelope → journal row AND execution example both
  hold the verbatim envelope id + user:u-42. Live drill on flow-5 confirms
  entry rows carry event_id. 66 tests green across the suites.

## Phase 8 — Strangle the WS dialect  ▶ UNPARKED (2026-07-31)  ⚠ the only wire-changing phase

> Unparked to make the flow canvas bus-driven, which is the precondition for a
> single consolidated event surface. **Tiers A and B are DONE**; Tier C is
> mechanical and outstanding; **Tier D remains parked** and still rides with
> phase 9 — nothing in this pass needs it. The standing rule is unchanged: NEW
> push-style events go on the bus (a tag + allowlist entry), never as a new
> WSMessageType.

Migrate the legacy WS dialect one class at a time: dual-publish the tag
twin → move that class's frontend consumers from `cm.on('on_<type>_msg')` to
bus subscriptions → delete the class. No big-bang cutover.

**Detail (analyzed 2026-07-22 — full two-sided rescan):** the "31 classes"
framing was wrong. Reality: 38 `WSMessageType` members / 21 frontend-dispatched
types, of which only ~14 are EVENT-shaped. Phase 8 strangles the EVENT
dialect; streams and RPC stay off the bus BY DESIGN (they are not events).

*Tier A — free wins (delete, no migration):* `transcript_msg`→`on_stream_msg`
(zero subscribers), the `on_bin_msg` ArrayBuffer path (zero subscribers),
`entity_msg` (explicit no-op), plus the backend classes with no constructor
anywhere (Echo, Compute*, CommandStatus, ClientReady, PtyOutputMessage as a
CLASS — audit each, then delete).

*Tier B — the flow pair (flagship migration):* `flow_run_event_msg` +
`flow_node_status_msg`. Consumers today are DISJOINT from the bus (GraphWorkflows
store + proc-watch ride the legacy pair; only journeys ride tags). Needs:
emit `graph_workflow.node.status` + full run-event twins (REVISES the phase-2 position —
"run-internal stays off the bus" was about routing, but the WS mirror already
ships every node status to the app, so tag form adds no traffic), move
`graph-workflows/store.ts` + `proc-watch.ts` to `useOnTag`/EventBus, delete
the two classes AND the agenticFlows EventEmitter re-emit layer (the last
journey-era machinery).

*Tier C — singleton status pushes (the burn-down bulk, ~9 classes, each ONE
emitter + ONE consumer):* `toplog_state`→`system.toplog`, `privacy_mode`→
`system.privacy`, `cloud_login_status`→`auth.login`, `cloud_connection_status`
(node.* twin already exists from phase 6 — consumer moves, class dies),
`auth_expired`→`auth.expired`, `hub_client_error`→`hub.error`, `llm_config`→
`auth.oauth`, `recovered_msg`→`agent.recovered`, `broadcast('tabs_changed')`→
`entity`-driven or `tabs.changed`. Mechanical recipe per class: twin emit →
allowlist pattern → move consumer → delete TS interface + CM case + backend
class + enum member.

*Tier D — the two whales, SPLIT OUT as phase 8b:* `data_op_msg` (THE entity
invalidation channel, 6+ consumers incl. the FlowSync store) and
`flow_data_msg` (watcher-scoped per-entity streams). Blocker: both are
WATCHER-SCOPED per client today; the bus forward is pattern-level to ALL
clients — strangling them requires **per-connection tag subscriptions**
(client declares patterns/targets over the WS; backend forwards matching
frames to that client only — law 6 applied per-connection). That machinery
overlaps phase 9's scope-authorization and should land WITH it. Until then,
`entity.*` stays off the allowlist exactly as phase 3 decided.

*Keep off the bus permanently:* `rest_api_msg`/`response_msg` (RPC pair),
`pty_output_msg` (high-frequency ordered stream with seq replay),
`control_msg`/`oauth_msg`/`ui_command` (session control), ping/pong/hangup
(protocol). Transport lifecycle (`on_open`/`on_reconnected`…) is
ConnectionManager's own domain — not messages.

*Order:* A (deletes) → C one class at a time (lowest risk, fastest burn-down)
→ B (flagship, needs the flows-UI validation drills) → 8b deferred to ride
with phase 9. Burn-down metric: EVENT-dialect classes remaining (start ~14;
after 8a target: 2 — the whales).

### Log

**2026-07-31 — Tier A ✅.** Deleted 8 zero-constructor classes and their enum
members from BOTH `api/messages.py` and the then-stale `api/api_types/messages.py` (2026-08-29: the fork is gone — `api_types/messages.py` is the single definition site, `api/messages.py` re-exports + app-only frames)
(29→21 and 20→12): Echo, Hangup, Stream, Transcript, ComputeExe, ComputeCtrl,
CommandStatus, ClientReady, plus the orphaned `ExeMessageSubType` /
`CtlMessageSubType`. **Correction to the plan's Tier A list: `EntityMessage` and
`ComputeMessage` are NOT deletable** — they are the base classes of
`DataOpMessage` (the entity invalidation channel) and `ResponseMessage` (the
WS-REST RPC). Only their wire semantics are dead. TS left alone: its
`ControlMessage` is `{state: boolean}`, a different shape from the backend's
`{subtype, content}`, and `FlowSync/store.ts` subscribes to it — dead on arrival,
but not free to remove.

**2026-07-31 — Tier B ✅.** `graph_workflow.run.event` + `graph_workflow.node.status`
replace `flow_run_event_msg` / `flow_node_status_msg`. Both classes, both enum
members, the TS interfaces, the two dispatch cases, the two CM handlers and the
`GraphWorkflowsClient` EventEmitter/`bootstrap()` re-emit layer are gone; the two
payload shapes are now plain types on the service.

Implementation note: the twins are emitted **inside `_broadcast_run_event` /
`_broadcast_node_status`**, not at the 12 call sites — every site already
funnelled through those two helpers, so nothing can be missed. They reuse
`_emit_flow_tag`, inheriting `target` and `ctx.scope` (which is what keeps the
subscription self-loop brake working). Both helpers stay `async` and keep their
names because every call site awaits them, but the delivery underneath is now a
synchronous bus emit that no slow WS client can stall.

Four things had to ride the twin or something breaks silently, all pinned by
`test_the_bus_twin_carries_everything_the_ws_dialect_did` (falsified: dropping
the counters fails it): `queued`/`active` (read off `_node_rt` at emit time,
stored nowhere else), `detail.process_id` (the only thing `proc-watch` attaches
to), the run-internal `kind: event` beats (the edge-pulse input, which the
boundary tags never carried), and `target` (how a client filters to one flow).

Consumers adapt the envelope at the subscription boundary in
`GraphWorkflowsView.tsx` rather than rewriting `store.ts` / `proc-watch.ts`:
`target` supplies `flow_id`, `data` supplies the rest. Two fixes fell out — the
TS `phase` union gained the `waiting` value the backend has always emitted
(`manager.py:739`), and the header "connected" dot now follows the real socket
instead of a one-shot bootstrap promise that could only ever resolve true.
`test_run_boundaries_emit_flow_tags` had its ORDERING assertion scoped to
boundary tags; its per-event `target`/`scope`/`run_id` invariants deliberately
still cover the twins.

Verified: 4556 backend unit tests pass; `ui` unit project 3083 pass (the one
failure, `cloud-manager-hub-identity`, reproduces on unmodified code).

## Phase 8c — Triggers become EMITTERS (phase 4's deferred half)  ✅

Phase 4 shipped `event → trigger`; the reverse was deferred to phase 6 ("their
`fs.*`/`time.*`/`hook.*` emission adapters land in phase 6") and phase 6 closed
without it. So a fire produced only a JSONL row, no surface could show a rule's
cause beside its effect, and the Triggers and Signals screens shared zero rows
of data. This closes that, and the two screens merge into one **Events** screen.

**Emitted** (`flow_sdk/builtin/trigger_on_tag.py`, the standard `<family>_on_tag`
shape): `trigger.fired`, `trigger.suppressed` (`reason_code` ∈ storm |
confirm_failed | disabled | self_loop), `trigger.failed` (`stage` ∈ action |
flow_activation), and `hook.<snake_event>` once per inbound webhook.

**Three corrections to the phase-4/7 plan, each load-bearing:**

1. **`hook.<EventName>` is unsubscribable.** `grammar.TAG_PATTERN` is
   lowercase-only, so `hook.PostToolUse` would emit fine (the bus is permissive)
   but no TAG trigger or flow subscription could ever name it —
   `validate_bus_pattern` rejects the pattern at save. Snake-cased via
   `hook_event_tag()`; pinned by a test.
2. **No `fs.*` / `time.*`.** An FSOp trigger IS the watcher and a schedule
   trigger IS the job — no file watch or timer exists here without a rule
   attached, so a source event beside the fire is the same fact twice (and gives
   a user with rules on both `fs.*` and `trigger.*` two runs from one save). The
   "no rule matched" case those families exist to expose is structurally empty
   for fs/time. `hook.*` IS emitted because one webhook fans across N triggers
   and matching none is the common case.
3. **Phase 7's "trigger-log already embeds the envelope" was never true.**
   `append_entry` copies a FIXED key set and silently dropped `event=`. The row
   now carries `event_id` plus a lean `cause_*` trio — not `model_dump()`, whose
   `graph_workflow.*` payloads carry stdout tails.

**Self-loop brake (a latent bug, not a new guard).** `trigger.*` is a pattern a
user could already save. The moment `trigger.fired` existed, a rule on it fed
itself, bounded only by the storm cap — containment, not correctness. TAG fires
now drop when their causing envelope already carries the trigger's own target in
`ctx.scope`, mirroring `manager.py`'s flow-subscription brake, and propagate the
causing scope forward so A→B→A dies too. Falsification test: remove the brake
and the counter climbs past 1.

**New bus primitive** — `make_event` + `publish` beside `emit`. `emit`'s
zero-subscriber fast path returns None, so a log row's `event_id` would exist
only when somebody happened to be listening; the join between a row and an
envelope has to hold always. `emit`/`deliver` are unchanged.

**Forwarding: nothing new joins the allowlist.** By ws_forward's own admission
test, FSOp fires ride a user-tunable `debounce_ms` and hook fires are per tool
use, so `trigger.*` fails AS A FAMILY, and a family is admitted whole. The app
reads fires over REST (`trigger/runs`, folded by `flow_sdk/automations/runs.py`) until **per-connection
tag subscriptions** (phase 8b/9) make `target: trigger:<id>` a bounded lane —
the same blocker `entity.*` and `data_op_msg` already wait on. Pinned by
`test_trigger_family_is_not_forwarded_because_fsop_and_hook_are_per_item`, whose
deletion is the only way to add the pattern.

**Still outstanding:** the fire paths still emit at their own call sites rather
than through one `record_trigger_outcome` seam — each kind calls
`activate_flows_for_trigger` / `run_trigger_actions` itself, and only TAG writes a
start row plus a `tag_fire_done` row (schedule and FSOp write one row after the
work). A matched HOOK fire now writes a row (2026-10-05, docs/automations.md).

### Log
- 2026-08-05 — shipped. Adapter + bus primitive + log-key alignment + the
  self-loop brake; emissions at all four fire paths. UI: Triggers + Signals
  merged into `/dock/events` (`triggers`/`signals`/`cron` kept as aliases).
- 2026-10-05 — the Events screen became Automations (`/dock/automations`, its
  Runs and its Event bus); `events`/`triggers`/`cron`/`signals` are retired and
  forward to it. See docs/automations.md.
  Live drill on dev-1: `trigger.fired` observed in `/debug/observed_tags`, a
  50-file batch yields exactly one envelope, log rows carry `event_id`, and
  "Run now" on a schedule rule lands a row in the feed within one poll.

## `app.ready` — the backend lifecycle signal  ✅ (2026-09-08)

The first backend-emitted tag under the `app` family, which until now meant
"frontend-emitted". Emitted once per boot from the tail of `_on_server_startup`
(`flow_sdk/server/app.py`), and forwarded (`FORWARDED_TAG_PATTERNS`) so a client
that is already up hears it directly.

**The emit order is the contract, and it is load-bearing:**

```
await first_bootstrap_served.wait()      # "ready" = someone asked for their world
await gather(_system_content_index_task) # the shipped assets are now indexed
await reconcile_wizard_triggers()        # ...and their triggers are armed
publish_tag(make_tag_event("app.ready", …))
```

Steps 2 and 3 are what make the event mean anything. A Wizard shipped in a system
project is discovered ONLY by the detached system-content index, and the bus has
no durability (law 4): an unarmed subscriber at emit time does not receive the
event late, it never receives it at all — and nothing anywhere would say why.
Never reorder these four lines.

**Once-per-machine lives on the TRIGGER, not on the event.** `Trigger.fire_once`
suppresses a fire when `counter >= 1`, so the emitter needs no gate and an
ordinary lifecycle event can fire on every boot. That is also why a wizard's
declared subscription is a real `Trigger` row rather than the in-memory
`subscriptions:` arming a GraphWorkflow uses: an in-memory subscription has
nowhere to keep a counter across a restart.

**Delivery is best-effort; the durable record is elsewhere.** `ws_forward._recent`
is a bounded 200-entry debug ring for the Signals feed's first paint, not a
delivery mechanism — a client connecting after the emit gets nothing live. What a
late reader (or the container test) reads instead is the fired trigger's
`counter` / `last_triggered` and the trigger-log JSONL row, whose
`cause_event_id` joins back to this envelope's id.

### `app.tab.ready` — a UI is there to be talked to  ✅ (2026-09-23)

`app.ready` says the BACKEND is up. It fires when the first bootstrap is served,
which no tab has to be present for and none is known to — so a wizard that ASKS
the person something cannot start on it: the question has nowhere to go.
`app.tab.ready` is emitted per TAB, from the WebSocket frame handler
(`flow_sdk/server/routes/websocket.py`), on the first `browser_context` frame of
each connection.

* **`browser_context`, not `presence`.** `presence` goes out the instant the
  socket opens. `browser_context` carries the current URL and is re-sent on every
  navigation, so its first frame means a route has loaded, not that the app began
  mounting.
* **Per tab, so per load.** A reload drops the socket and opens another; a new
  window is one more; an app restart brings a new backend and a new tab. Each
  emits it. A subscriber that must run on every load subscribes here without
  `fire_once`; one that wants it only the first time ever says so with a
  `fire_once` trigger — the `llm-setup` wizard does: the first tab after install
  runs it, because its chooser and its questions need someone looking.
* **It waits for the same thing `app.ready` waits for.** The emit awaits
  `bootstrap.system_content_ready`, set right after `reconcile_wizard_triggers()`
  in `_app_ready_signal`. Emitted earlier, an unarmed trigger would never hear it
  (law 4), and a tab that left while waiting is not announced at all.
* **The frontend still cannot emit to the backend bus** (the app→backend
  direction above stays deferred): the backend derives this from a frame the UI
  already sends. No frontend change.

### Wizard triggers — derived, reconciled, pruned

A `Wizard` asset declares its own subscriptions in `wizard.json`
(`triggers: [{on, fire_once, target}]`). `reconcile_wizard_triggers()`
(`flow_sdk/server/builtin_triggers.py`) turns them into TAG trigger rows.

This is deliberately NOT an indexer hook: nothing in this tree creates a
control-plane entity as a side effect of indexing an asset, and `Trigger(...)` is
constructed in exactly two places, both seed paths. The reconcile is a third seed
path — structurally `set_service_triggers()` with a computed spec list.

Two consequences worth knowing:

* `_register_post_save` now arms TAG triggers (it handled SCHEDULE and FSOP
  only). Required, not incidental: wizard triggers are seeded AFTER the
  `start_tag_triggers()` boot sweep, so without it they wait for the next
  restart — silently.
* The orphan **prune is a first** in this tree; nothing else deletes a derived
  entity when its asset stops declaring it. It is scoped to the `wizard_` uname
  prefix, and that prefix is the whole safety argument: unames are minted from
  the asset slug, so a user-authored trigger can never land in the namespace.

---

## Phase 9 — Recorder + policy hardening  ☐

`EventBus.on("*", sink)` recorder interface; the four jsonl sinks (RunJournal,
trigger-log, transcript, I/O records) re-homed as instances of that subscriber
shape. `ctx.scope` delivery-authorization (role-walk-scope at delivery) — the
precondition for hub-origin events entering flows.

### Log

## Phase 10 — Vocabulary cleanup  ☐

Resolve the `toplog` collision (it uses "tags" for logging filters); enforce
the naming rule — anything still named `event`/`message`/`op` outside engine
internals is renamed or scheduled. End state: one word, one bus, emitters and
subscribers all the way down.

### Log

## `dataset.rows.changed` — rows of a dataset were written  ✅ (2026-10-10)

| site | tag | target | data |
|---|---|---|---|
| every row write of `Dataset` (`append`, `put`, `put_many`, `sync`, `delete_rows`, `rename_row`, `annotate`, `set_data`) | `dataset.rows.changed` | `dataset:<id>` | `{op: put \| delete \| rename \| sync, keys (at most 100), count, version}` — keys, never values; `version` is the rows as a whole after the write |

The event's `ctx.scope` is `["kind:<row kind>"]`, so a rule checked into a project names its rows by
kind — `"tag": {"on": "dataset.rows.changed", "scope": ["kind:--acme--.crm.task"]}` — the same file on
every clone, where the dataset's id (the target) is one machine's.

One event per CALL (a sync of two thousand rows is one), forwarded to the app
(`FORWARDED_TAG_PATTERNS`); TypeScript listens with `dataset.onRowsChanged(handler)`. A writer that
is not the server (a sync script) has no bus the app can hear, so it tells the instance
(`Dataset.announce` → the `rows-changed` action, which only emits). Laws 4 and 5 apply as written:
nothing is stored and nothing is replayed — a listener re-reads the rows it shows. What the bus does
not replay, the listener recovers by comparison: `version` (`layout.rows_version`, a stat digest of
the row files, so any write by anyone moves it) rides on every event and on `GET rows`, and
`onRowsChanged` asks `GET rows-version` when its socket reconnects — one small read — and calls the
handler once with `{op: sync, keys: [], count: 0, version}` only when the version is one it neither
heard nor its dataset instance read. The event is enough: no timer, no re-read on focus.

## `sentry_info.changed` — a box's browser error-reporting config changed  ✅ (2026-11-18)

| site | tag | target | data |
|---|---|---|---|
| `instance_settings/sentry_info.py` `_announce`, after a sync changed the EFFECTIVE value (set, replaced or cleared) | `sentry_info.changed` | `sentry_info:local` | `{sentry_info: {dsn, environment} \| null}` — the same public fields the bootstrap carries |

Forwarded to the app (`FORWARDED_TAG_PATTERNS`); the UI listener (`ts_sdk/src/services/sentry_info.ts`) mirrors it into
`bootstrapInfo.sentry_info`, which the Sentry lifecycle follows. A sync that only re-confirms the value emits nothing, and
an expiry is not announced (it takes effect on the next bootstrap). Not stored and not replayed (laws 4 and 5): a page
that missed it reads the right value from its next bootstrap. It replaces a `sentry_info_msg` WebSocket type that was
never released, so no migration is needed.

## `secrets.changed` — a secret vault was unlocked or locked, or the vaults here changed  ✅ (2026-12-24)

| site | tag | target | data |
|---|---|---|---|
| `secrets/access.py` `announce_changed`: a vault's access differs from its last answer (its state, who is being asked, why it failed, who waits), or a vault was added, removed or picked | `secrets.changed` | `secret_manager:vaults` | `{}` — no name, no value |

Forwarded to the app (`FORWARDED_TAG_PATTERNS`): `credentialsService.onVaultsChanged` reads the vaults again, on this
event and after a reconnect, so the footer icon follows `flow secrets open` in a terminal. Asking and getting the same
answer emits nothing. See [secret_share](secret_share.md#unlocked-or-locked--a-managers-access).

`cloud_driver.changed` (`core/cloud_drivers.py`, target `cloud_driver:<name>`, data `{}`) says the same of a cloud's
command line: signed in or out here, a sign-in started, failed or was cancelled, or its login linked to another browser.
Every row that shows it asks again, in every window.

## `browsers.changed` — this computer's browsers, or the selected one, changed  ✅ (2026-12-25)

| site | tag | target | data |
|---|---|---|---|
| `core/browser_drivers.py` `changed`: a browser was made, deleted, renamed, hidden or reset; another was selected, or browser control turned on or off; a driver's setting, an error or a check result was saved; Flowpad started or stopped a window | `browsers.changed` | `browser:list` | `{}` |

Forwarded to the app: `Project.onBrowsersChanged` reads `browser-status` again, on this event and after a reconnect.
Saving what was already there emits nothing, and neither does reading. Most of these writes run in a worker thread or
in another process (a script, a session's browser tools), whose bus has no clients: `tags/relay.py` `tell_app` hands
the tag to the server's loop, or posts it to the app. With no app running it is not said, and nothing is lost: the
list is read from disk. See [browser-drivers](browser-drivers.md#making-a-browser-of-flowpads-own).

## `context.changed` — what an entity is linked to changed  ✅ (2026-12-26)

| site | tag | target | data |
|---|---|---|---|
| `db/drivers/sqlite/context_mirror.py` `announce_context_changed`, after the commit of a save that added or removed a context entry: once for the entity and once for each entity linked or unlinked | `context.changed` | `<type>:<id>` | `{}` |

Forwarded to the clients (`FORWARDED_TAG_PATTERNS`), but only for an entity some page watches (`WATCHED_ONLY` in
`tags/ws_forward.py`): a mail sync links messages by the thousand. `onContextChanged(typeId, …)` in the
TypeScript SDK has a list read `context-relations` again, on this event and after a reconnect. A save that leaves the links as they were says nothing.

## `dependencies.changed` — a project's packages are done being fetched  ✅ (2026-12-28)

| site | tag | target | data |
|---|---|---|---|
| `builtin/project_dependencies.py` `_fetch_ended`: the last fetching resolve of the project ended (opening it, adding a package, "Fetch missing") and no other is queued | `dependencies.changed` | `project:<id>` | `{}` |

Forwarded to the app. A page asks for the dependencies with `now=1` and is answered at once, `resolving` true, while
such a resolve fetches and indexes; `onProjectDependenciesChanged` in the TypeScript SDK then has it ask again, on this
event and after a reconnect. A page that was not answered in the middle of one asks nothing.

## `sealed_values.changed` — a conversation's sealed values changed

| site | tag | target | data |
|---|---|---|---|
| `secrets/sealed_transfer.py` `sealed_changed`: a sealed message arrived, was sent or answered here or from another of this person's computers, or was withdrawn | `sealed_values.changed` | `conversation:<id>` | `{}` — no name, no value |

Forwarded to the app (`FORWARDED_TAG_PATTERNS`): `credentialsService.onSealedChanged` has the conversation's card read
again, on this event and after a reconnect. The conversation itself is not announced, so nothing else reads. See
[secret_share](secret_share.md).

## `agent.no_token_source` — nothing can fund a process's harness  ✅ (2026-11-22)

| site | tag | target | data |
|---|---|---|---|
| `cli_drivers/llm_source.py`: a turn was refused (the budget is spent, the login expired, the plan has no tokens left) and `resolve_llm_endpoint` (a spawn found no usable source) | `agent.no_token_source` | `agentic_process:<id>` | `{worker_type, code, endpoint_typeid, project_id}` — `code` is the `LLMSourceRefusal` that names the fix (`budget_used`, `signed_out`, `plan_limit`, …), `endpoint_typeid` the source it is about, `project_id` the project whose answer it waits for |

**Detection.** Whether a hub budget has money is the hub's answer, given at invoke time, so a spent
budget is learnt from a refused turn: the hub's 429 sentence (`limit 'cost_usd_total' exceeded on
endpoint …`) is classified `budget_used` (`classify_limit_reason`), and `latch_turn_failure` — the
one seam every harness's frames pass — marks the endpoint that was funding the process
(`BUDGETS_USED`). A marked budget is an ineligible `LLMSource` (`reason_code: budget_used`), so the
funding record, the footer chip and the next spawn's launch failure (`budget_used`, fix `upgrade`)
all say the same thing. The mark is dropped when the hub reports money left on the chain again
(`recheck_budgets_used`, asked on a spawn and on a funding refresh).

No other source ever takes over by itself: the session pauses and a person picks
([llm-endpoints §4](snippets/llm-endpoints.md)).

One event per refused turn or spawn, forwarded to the app (`FORWARDED_TAG_PATTERNS`). Two listeners:
`ui/src/components/upgrade/UpgradeScreen.tsx` opens the Upgrade screen on `budget_used`, and
`ui/src/components/token-source/SignedOutDialog.tsx` asks what to run on for a login or a plan — only
in a window that has the paused session open, so an automation never raises it. Not stored and not replayed (laws 4 and 5): after a reload
the same state is in the funding record, and the chat's own card opens the screen.
