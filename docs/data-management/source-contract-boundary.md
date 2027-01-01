---
id: 5b7f5f93-090e-46d1-9a21-eeda92525e3f
---
# The source contract and the sync runtime

Two layers, one dependency direction. Read this before touching either.

## The contract: `flow_sdk/sources/`

A **source** is an async session over one remote or local system:

```
async with await source.open() as live:              # a DataSource: its driver binds config + credentials
    async for page in live.pages(): ...; await page.ack()   # from the row's cursor; ack moves it
    s = live.source
                                                      # (in contract terms: SomeSource(SourceBinding(...)))
    item  = await s.get(origin)                       # SourceItemSpec | None — None only on confirmed absence
    page  = await s.fetch(cursor, page_size=…, narrow=…)  # DataPage(items, next_cursor); the query is s.query()
    async for item in s.iterate(narrow=…): …
    async with s.open(file) as chunks: …             # Openable (and ByteStore, which is Openable + write/delete)
    await s.write(path, chunks)                       # ByteStore
    sent  = await s.send(MessageData(...))            # Messaging — attachments are local files
    reply = await s.reply(origin, MessageData(...))   # Messaging
    await s.react(origin, "👍"); await s.unreact(origin)   # Reacting
    await s.mark_read(origin, True)                   # ReadMarking — only while s.writes_read_state()
    entry = await s.answer_entry(origin, CalendarAnswer.ACCEPTED)   # EntryAnswering — a calendar invitation
    await s.notify(DataSourceEvent(...))              # every source; one on_change handler per session
```

Values are frozen `DataSpec`s: `CloudOrigin(kind, namespace, key, url|None)` (identity is the
triple), `SourceItemSpec(origin, data)`, `FileData`, `RecordData`, `MessageData` (+ `UserProfile` for
sender and recipients, and `MessageFileData` for the files a message carries), `ReactionData` (an emoji on a
message — a change of state reported as `SET`, `ADD` or `REMOVE`, never a message of its own), `ReadData`
(the account owner's read state of a message changed at the provider — also a change of state, never a
message; the state at fetch time rides the message itself as `MessageData.read`, `None` when the provider
does not say), `DataPage`,
the `DataQuery` family, `DataSourceEvent`. A source class extends one
**family** — `ObjectSource` (files), `RecordSource` (records), `EventChannel` (a record source of calendar
entries) or `MessageSource` (a record source of messages) — which is declared, because it is what the items
ARE and where the application lands them;
the conformance kit checks the listed items match it. A family also carries the facts only its kind has,
declared on the class: a `MessageSource` says which files `send` takes (`files: FileSupport` — kinds,
sizes, files per provider message, captions), whether a reply `quotes` the message it answers, and how many
reactions one person keeps on a message (`reactions_per_actor`). Capabilities are protocols discovered by
`isinstance` (`Readable`, `Listable`, `Mutable`, `Openable`, `ByteStore`, `Messaging`, `Drafting`, `Reacting`,
`ReadMarking`, `InviteAnswering`, `EntryAnswering`), never declared. Failures are one `SourceError` family
(`AccessDenied`, `SourceUnavailable`,
`NotFound`, `Unsupported`, `InvalidCursor`, `Rejected`, `OutcomeUnknown`), each also subclassing the
closest built-in. A source class is the same object whether it ships in `flow_sdk`, is authored as an
asset and runs in a source host, or is reached over REST from a worker — the conformance kit
(`flow_sdk/sources/testing/`) is what makes that a gate rather than a claim.

A source never times itself. It may not hold a read- or send-level deadline or semaphore — the
engine's limit and Stop are the one clock — and a per-request transport timeout stays a transport
detail. What it does is cooperate: code blocked in a `_blocking` thread registers how to free it with
`on_stop(fn)` (the gmail driver closes its socket), and a long read may say where it is with
`report_progress(page=…, checked=…, worker_id=…)`. Both read a context the engine sets; neither
imports it.

The contract package imports `flow_sdk.schema` and the standard library. It never imports
`flow_sdk.builtin`, `ingest`, `stream_inbox`, `blocks` or `server`; `tests/unit/assets/test_runtime_boundary.py`
pins that in a fresh interpreter.

## The runtime: `flow_sdk/ingest/` and its neighbours

Everything the contract deliberately refuses is an **application** concern, and it lives here:

| Mechanism | Where | Why it is not in the contract |
|---|---|---|
| Polling and the attention fast lane | `ingest/poller.py`, the heartbeat | Scheduling is policy; the contract answers "what is there now" |
| `_inflight` exclusion | `ingest/poller.py`, `ingest/sync.py` | Concurrency across sources is the runtime's |
| Read and send limits, the one Stop, per-driver slots, read progress | `ingest/read_run.py`, `ingest/sync.py`, `ingest/driver_runtime.py` | A driver declares `limits` in its manifest; the clock, the stop and the pool are the runtime's |
| The source's position (`DataSource.cursor`, row-only) | `builtin/data_source.py`, `ingest/session.py` | Durable resumption is the runtime's; a source only hands back an opaque token where it documents durability |
| Idempotent writes: natural key + content digest | `ingest/ingestor.py`, `fs_store/serializer/db.py` | The contract returns values and writes nothing |
| Health and parking (`config_error` stops, `transient` retries) | `ingest/health.py` | The contract raises; classifying a raise into a verdict is policy |
| Reflection (`none` / `copy` / `symlink`) and `reindex_paths` | `ingest/reflect.py` | Where bytes land is the source ROW's choice, not the provider's |
| Stream inbox projection, owner partition, reconcile lane, storm caps | `stream_inbox/projection.py` | A message's placement in a person's stream inbox is a product rule |
| Message files: checked against `files` before any provider I/O, fanned out one per provider message, inbound bytes copied inside the session to the source's data dir | `ingest/driver_runtime.py`, `sources/files.py` | Where bytes land and when a send is refused is the runtime's; a source only opens and sends |
| Reactions folded into state on the message they name (`SourceItem.reactions`, projected onto `FlowMessage.reactions`) | `stream_inbox/reactions.py` | A reaction report is a delta or a snapshot; holding the state it applies to is the application's |
| Allowlists, `open_inbound`, self-address loop guards | `builtin/agent_serve.py`, `stream_inbox/agent_scope.py` | Who may drive an agent is policy |
| Pipes: `ConsumerPosition`, `page_after`, `StreamInbox.listen`, `FolderChanges.listen`, `Delivered.ack/reply` | `blocks/`, `builtin/consumer_position.py`, `builtin/ingest_order.py` | At-least-once consumption with a durable watermark is what the contract explicitly scrapped as an SDK feature |
| Hub relay, agent places, adoption hints | `builtin/agentic_process/*`, `builtin/agent_places.py` | Which machine holds the send-capable session is deployment |
| Registry, source hosts, trust, venvs | `sources/registry.py`, `sources/runtime.py`, `sources/host/` | Loading and running a source is packaging, not the source's own contract |

The dependency runs one way: the runtime imports the contract. A special case that only one
provider needs belongs as a trait or method on that provider's class, never as an `if provider ==`
on the runtime.

## Read state: one rule, both ways

A message's read state is the account owner's, of a message they received — never a delivery receipt.
Two facts are kept per message: `SourceItem.read`, the provider's state as last known, and
`FlowMessage.is_read`, what the person sees. `flow_sdk/stream_inbox/reads.py` holds the one rule between
them:

- a provider report (`MessageData.read` at birth, a `ReadData` item after) that **differs** from
  `SourceItem.read` is a change made there — both move to it;
- one that **equals** it changed nothing there (a redelivery, or the echo of our own write) and is dropped,
  so it never undoes what the person did here since;
- a mark made here is written to the provider (`ReadMarking.mark_read`) when the channel can and the
  source's own setting says to (`writes_read_state()` — off by default: it changes a real mailbox). Once
  written, `SourceItem.read` holds it.

No timestamps: the rule compares states, so duplicate reports, retries and restarts converge. Gmail is the
first driver on it: `\Seen` at fetch, flag changes since the last read through CONDSTORE (the cursor
carries the mailbox's change counter), and `mark_read_in_gmail` on the source for writing back.

A channel states its side in its capabilities value: `read_state` (`none`, `arrival`: each message says so as it
arrives, `followed`: later changes come too) and `keeps_unread` — **a pull leaves unread at the provider what the owner
has not read**. `capabilities_for(config)` answers for one source where a driver serves several services (`agent`).
The shared suite holds a polling channel that states both to it.

## Two words that are easy to confuse

- **`origin_kind`** is what a source *type* claims (`slack`, `gmail`); it must be unique across
  registered types — the older registration wins a conflict and the loser is shown in the footer.
- **`namespace`** is per *row* (`<workspace>/<channel>`, `<address>`, a bucket, a root); the class
  computes it from the row's config. Together with `key` they make the origin triple.

Related: [data-sources.md](data-sources.md) (the runtime in detail), [data-source-asset.md](data-source-asset.md)
(a source type as a folder asset), [items_origins.md](items_origins.md) (origins),
[data-source-layers.md](data-source-layers.md) (the layers around both).
