---
id: b770917a-16b3-5ecc-a8e3-b4a0804915fc
---

# Server Boot & Bootstrap Flows

How the backend goes from process start to serving requests, what runs where
(inline vs detached), and the rules that keep startup and the bootstrap
endpoint fast. The bootstrap request budget is **under 100ms**, including the
first request after listening and cache expiry. Optional runtime discovery
does not participate in SDK or router readiness.

## The three flows

```
process start ──► local identities ──► start services ──► warm bootstrap ──► listening
                                           │ (spawns detached tasks)
                                           ├── transcript catch-up walk
                                           └── system content index

first client ──► GET /api/v1/graph/bootstrap ──► SDK ready ──► router ──► primary content
                      (core payload, cached 30s)                          │ (paint)
                                                                         └── asyncSdkInit
                                                                             ├── info
                                                                             └── shared lazy reads
```

## 1. Process start (`flow_sdk/server/run.py`)

- Singleton lock per instance (`~/.flow/instances/<name>/server.lock`) — a
  second `flow_sdk.server.run` exits immediately.
- `MINIHUB_RELOAD=true` runs uvicorn with a watchfiles supervisor (dev only;
  splits PTY state across processes — never use under Electron/prod). Default
  is a single process.
- The Electron desktop app runs a **monitor** parent that health-checks
  `/api/v1/health/status` and restarts the server after 3 consecutive
  failures. Anything that stalls the event loop long enough to fail health
  checks therefore causes restart loops — see the off-loop rule below.

## 2. Server startup (`flow_sdk/server/app.py:_on_server_startup`)

Runs once per process before listening. `_ensure_local_entities` establishes
the filesystem and local user/project/workspace/compute-node identities once.
After service imports register their entity types, `initialize_bootstrap`
warms the complete type payload and core response. Warming schemas earlier
is insufficient: late type registration invalidates them.

Discovery and indexing run as **detached tasks**. A detached coroutine must
still move filesystem walks and parsing off the event loop:

| Task | What it does | Where the work runs |
|------|--------------|---------------------|
| `capability-discovery` | env probe for claude/codex/chrome | subprocess |
| `pty-recovery` | respawn visible sessions whose worker died | loop (cheap) + 5s watchdog |
| `transcript-full-scan` | every transcript ahead of its cursor, once a minute | child process (see §3) |
| `transcript-fast-scan` | follow live sessions' transcripts every 5 s | loop (stat per session) |
| `system-content-index` | system projects + markdown docs + assistant assets | DB-bound, hash-gated (see §4) |

## 3. Transcript scans

Claude/Codex/Copilot CLI sessions write JSONL transcripts on disk; the
backend follows them to power status, live transcript views, summaries, and
naming. It finds a change by looking, not from an OS file event — macOS
`fseventsd` was seen to deliver nothing for minutes (2026-12-05), and a silent
watcher looks the same as a silent session. Two scans end in
`TranscriptStreamerRegistry.notify_change`:

- **Fast scan**, every 5 s (`agentic_process/transcript_scan.py`): only
  sessions that have a worker. One query, one `stat` per session; a session
  with no session id yet asks its driver for its file.
- **Full scan**, once a minute on the heartbeat, starting after the first
  bootstrap (`transcript_streamer/catch_up.full_scan`): every transcript
  under the Claude and Codex folders. One at a time; its first run also closes
  the "modified while down" gap.

Four mechanisms keep the full scan near-free:

- **Persisted cursors** (`flow_sdk/transcript_streamer/cursors.py`):
  `~/.flow/instances/<name>/transcript_cursors.json` maps each transcript path
  to the `(size, mtime_ns)` last fully consumed. The walk skips every file
  whose stat matches (`registry.needs_catch_up`). Without this, a fresh
  process re-parsed the user's entire CLI history (thousands of files) from
  byte 0 on every boot. Measured: first boot parses everything once and
  builds the file; subsequent boots parse only the actively-written handful
  (2–4 of ~3,000).
- **Off-loop parsing**: `TranscriptStreamer.notify_change` runs
  `parse_delta()` (and the eager first-parse in the streamer constructor) via
  `asyncio.to_thread`. The per-streamer lock is held across the thread hop so
  delta state stays single-threaded. The walk's `rglob` + stat filtering also
  run in a thread.
- **Stat-before-parse cursor updates**: the registry stats the file *before*
  parsing and records that stat after. A file that grows mid-parse re-delivers
  on the next notification. Subscribers are idempotent — over-delivery is
  safe, under-delivery is not. Flushes are dirty-gated, atomic (tmp+rename),
  and ride the 60s idle sweeper plus end-of-walk and shutdown.
- **Release after dispatch** (`registry.catch_up`): the walk keeps a parsed
  streamer only when the subscriber claimed the session (an `AgenticProcess`
  owns it). The cursor row is what records "consumed"; an unclaimed streamer
  has no reader and would hold the whole transcript — unfolded and folded —
  until the one-hour idle TTL. Measured on 120 synthetic sessions (88 MB on
  disk): 120 streamers / 211 MB retained after the walk before this, 0 / 0.1 MB
  after, same 198,000 entries dispatched, same 120 cursor rows.
- **Parsing in a child process** (`transcript_streamer/catch_up.py` +
  `catch_up_child.py`): the walk hands its pending list to
  `python -m flow_sdk.transcript_streamer.catch_up_child` (stdin request,
  NDJSON records back — the same protocol as the indexer's `scan_child`), which
  parses one file at a time and streams back only the session id, the
  `session_meta` fact, the vendor and the pre-parse stat. The parent resolves
  owners with one `session_id IN (...)` query per 200 records; a file nobody
  owns (and no id-less running process could adopt) only gets its cursor row
  (`registry.mark_consumed`), the rest — rare — take `registry.catch_up`
  in-process. The child never opens the instance DB. Fail-open: a child that
  cannot spawn latches and the walk parses in-process; a stream that dies
  part-way hands the unfinished files to the same loop. Shutdown cancels the
  walk task, which kills the child. Measured on a fresh instance against the
  real `~/.claude` + `~/.codex` (5,442 files, same tip): in-process, the
  server sat at a median 83% CPU for 106 s and the `@local/status` call was
  p95 477 ms / max 922 ms; through the child, the server's median is 1.3%
  CPU (the child takes the ~95%), status p95 38 ms / max 95 ms, the walk
  takes 55 s, and the server's footprint peaks at 220 MB instead of 991 MB.
  Same cursor rows either way.

A session a process owns goes on where it stood. Its cursor row also holds a
`TranscriptCheckpoint` (`transcript_analyzer/checkpoint.py`): the place in the
file, what the file adds up to there, and where its last prompt, todo list and
plan stand. A streamer that is built again, after a restart or an idle hour,
reads those and the last 200-odd lines before that place (a message still open
in several rows, a call without its result) and delivers only what follows. The
last lines carry a checksum: a file that was rewritten is read and delivered
whole. A checkpoint is saved only once the owner has worked through everything
it was given, so a crash repeats the lines after the last save and never skips
one. A reader that needs more of the conversation (all prompts, the full
transcript) asks `TranscriptStreamer.whole()`. Rows of deleted transcripts are
dropped once per server run, a minute after its start.

History: before these fixes the walk parsed all 3,054 JSONLs synchronously on
the event loop every boot — one measured boot froze the entire loop for 68
seconds (no log line from any task, cron heartbeat 59s late), which the
bootstrap profiler mis-attributed to whatever step held the stopwatch, and
which failed monitor health checks.

## 4. System content index (`bootstrap.py:index_system_content`)

Once per process, detached from startup: ensures the system projects exist,
seeds Markdown entities for their `docs/` + `.claude/docs/` files, then runs
the hash-gated assistant-assets index (`ComputeNode._index_system_assets` —
skip-fresh, re-anchors `asset_ref` after install relocation; skips itself if
another index activity is already running).

This work previously ran **inline in the bootstrap request** on every cache
miss, unconditionally re-upserting per file. It must never return there.
The Welcome-favorite seed runs after this background index and is
onboarding-gated (one-shot per user). Protected-path cleanup reads a lightweight
DB location projection and inspects project metadata in a thread; hydrating
every Project and walking its metadata on the event loop can stall even a
read-only bootstrap request.

## 5. The bootstrap request (`bootstrap.py:bootstrap`)

`GET /api/v1/graph/bootstrap` caches core server fields for 30s under
`_bootstrap_lock`. It returns types/icons, local identities, paths, stored
login state, locales, supported pages, and privacy configuration. A cache
miss refreshes existing identity rows without repeating lifecycle setup.
Database replacement explicitly resets that setup through
`invalidate_bootstrap_cache(reset_local_entities=True)`.

Runtime and default project are stamped per request. A pending opening
project is consumed once; otherwise `Project.get_last_active` reads a sorted
DB location projection and hydrates only the most recent visible project.
It preserves locale and avoids constructing the full project population.
The middleware reports header timing in `Server-Timing` and logs elapsed
time when the complete bootstrap response body has been sent.

`sentry_info` (browser error reporting) is stamped the same way, per request and outside the
cache, and only for a sandbox runtime; a desktop, a browser tab and an agent always get an
explicit `null`. A sandbox PULLS the value: the hub POSTs
`POST compute_node/@local/sentry-info` (no body, and no write endpoint exists) on workspace-ready,
and `flow_sdk/instance_settings/sentry_info.py` reads `GET compute_node/sentry-info` from the hub
with the box's own login and keeps it in `config.json`. Only a 404/422 ("this hub has no such
action") clears it; any other refusal, or an unreachable hub, keeps it; and a value the hub has not
re-confirmed for 7 days reads as `null` from the next bootstrap on (nothing is broadcast on expiry).
A change emits the `sentry_info.changed` tag, which `tags/ws_forward.py` forwards to every open page. In the UI,
`ui/src/telemetry/sentry.ts` follows `dataContext.bootstrapInfo` and starts, restarts or stops
Sentry without a reload. **The Sentry SDK is not in this repository's bundle**: the UI loads it at
runtime, only once a valid `sentry_info` is present, from the hub's own origin at the fixed path
`/api/v1/sentry-sdk/browser` (the hub UI: `location.origin`; a sandbox: the hub's origin from
`desktop_info.cloud_app_url`, which must be https or a local dev host). The path is a constant
(`ui/src/telemetry/sentry-contract.ts`); no config names a script URL. A hub that cannot serve it
leaves Sentry off, and a desktop never requests it. The script defines `window.__FlowpadSentry` and
states a `contract` number the UI checks before using it; the hub repo builds and serves it.
**Trust:** loading this script widens what the UI trusts the hub for, from its *data* to its *code*: the
script runs in the UI's own origin with full page privileges. The `contract` check is a compatibility
check (the shape of 8 functions), **not** a security check, and `no-referrer` and the fixed path do not
change that. The origin comes from the box's own config (`cloud_app_url`), so whoever controls that
config controls which hub's code runs; that is the same control that already decides which hub the box
signs in to. A failed load is remembered per script URL for the page, and forgotten when the backend
connection comes back (no timer, no retry budget). `POST .../sentry-info` is not rate-limited on
the box: concurrent calls share one hub read, sequential ones each ask the hub, and the hub-side
throttle on its own triggers is the only limit.

**Rule: nothing on this path may walk a filesystem tree, parse files, or do
unbounded per-file DB writes.** The frontend's `initSdk` awaits this endpoint
before the first render — every Home load that lands on a cache miss pays
its full cost. Heavy one-time work belongs in a detached startup task (§2);
recurring freshness work must be hash/stat-gated.

After the response arrives, `initSdk` projects identity according to the
server-declared page set:

- **Hub-only** (the backend advertises no `desk` page): `CloudManager` receives
  the full bootstrap response and `initSdk` awaits that projection before the
  router renders. `bootstrap.user` is the authoritative cloud session,
  `cloudUrl` is the serving origin, and cloud connection status mirrors the
  existing `ConnectionManager` socket. Browser login/logout navigate to the
  same-origin `/api/v1/login` and `/api/v1/logout` routes; the Hub does not call
  desktop `/cloud/*` bridge endpoints.
- **Desktop**: `bootstrap.user` remains the local desktop identity while
  `CloudManager` seeds cloud identity and connection state from
  `desktop_info`. The SDK awaits this local seed before rendering; the later
  `/cloud/status` refresh and cloud-status WebSocket subscriptions belong to
  `asyncSdkInit()` and never gate the router.

The required `initSdk()` promise only seeds the registry, icons, known cloud
identity/privacy, local authentication, compute node, user and workspace. It
caches the default project without selecting it. Bootstrap is an immutable
snapshot (`observable.ref`); deferred info replaces the snapshot to notify
observers without recursively wrapping the entire schema payload.

Route loaders select the project from the URL or owning entity. An unscoped
context-neutral route can restore browser memory by ID, falling back to the
cached server default for a missing/inaccessible row. It never queries the
whole project collection. Explicit global scopes skip that restoration.
Project-context notifications continue to drive the project locale.

`asyncSdkInit()` owns optional info/sniffer work, desktop cloud refresh, shared
resource prefetch, live cloud/privacy/sentry-info listeners and proactive socket connection. It registers the
listeners before connecting and isolates each job's failure. Requested
workspace discovery also runs here, discarding a result if workspace selection
changed while discovery was pending. It never selects an active project.
Standalone SDK consumers call `asyncSdkInit()` after their primary content is ready; an
early call waits for successful core initialization. Browser Performance marks
`sdk:init:start`, `sdk:init:ready`, `sdk:async:start` and
`sdk:async:settled` distinguish core duration, navigation-to-ready and optional
completion. Optional jobs also publish their own start/settled marks.

## 6. Deferred runtime information (`bootstrap.py:info`)

Bootstrap advertises `info_available: true`. The app calls the shared
`asyncSdkInit()` promise after the selected content has resolved its identity,
record reference and body, then yielded a paint opportunity (two animation
frames). Shell paint alone is insufficient: mounted metadata widgets can
otherwise occupy HTTP connections ahead of the document read. One independent
job loads `LazyAsset.RuntimeInfo`, which fetches `GET /api/v1/graph/info`
through `dataManager`. This request and its sniffer
WebSocket watch never join SDK, router, or editor readiness. Older servers
without the flag retain their
bootstrap-provided status and do not receive an unsupported request.

`info` owns installed-agent/provider detection, cloud credential validation,
secret recovery notices, index/harness/capability summaries, sandbox discovery,
sniffer reconciliation, and stream inbox repair. It has a separate 30s cache and a
shared shielded task so concurrent requests do not duplicate work and a
disconnected caller cannot cancel another caller's computation. Individual
probe failures remain local to this optional response. Credential-dependent
startup services share the secret-recovery task without gating bootstrap.

Missing discovery stays unknown. Sniffer reconciliation waits for its own
readiness flag; late info seeds cannot overwrite newer sniffer commands,
index status, or capability refreshes. Cloud identity remains owned by its
existing manager. Deferred status changes notify mounted consumers without
remounting the editor.

## 7. Shared lazy resources (`ts_sdk/src/lazy/`)

`LazyAsset` names each shared read; `assetDefinitions` declares its loader,
parameter key, freshness policy and optional live subscription. The SDK facade
and React hooks use the same TanStack Query client. Add reusable reads here
instead of adding a component cache or a second in-flight promise.

```ts
import { lazyAssets, LazyAsset } from '@sdk/lazy';

const projects = await lazyAssets.load(LazyAsset.Projects);
await lazyAssets.prefetch(LazyAsset.ProjectResources, {
  nodeId, encodedName, includeSessions: false,
});
const catalog = await lazyAssets.refresh(LazyAsset.AssetCatalog);
```

`load` waits for the shared read and reuses fresh data, including an empty
result. `prefetch` fills the same cache without propagating an error to the
startup caller. `refresh` marks the entry stale and joins any pending read.
`invalidate` refetches observed entries and leaves unobserved entries stale;
events arriving during a read coalesce into one invalidation after that read
settles. Failures remain attached to the resource, with no automatic retry.

Components consume resources through `useLazyAsset` or a domain adapter:

```tsx
import { LazyAsset } from '@sdk/lazy';
import { useLazyAsset } from '@sdk/react/hooks';

const { data, isLoading, isRefreshing, error, reload } = useLazyAsset(
  LazyAsset.AssetCatalog, undefined,
);
```

The component renders its own pending/error/retry state. Known data remains
available during refresh; empty data is a completed load. A catalog failure
belongs in the navigator, an index-status failure in its indicator. Neither
replaces the editor or raises a bootstrap error.

`priority: 'demand'` is the default: a selected view or opened control may
start its required read immediately. Background adapters wait for
`usePrimaryContentReady()`. `PrimaryContentProvider` resets readiness per
navigation without remounting editors; selected content registers pending
identity, reference, body and Suspense work through
`usePrimaryContentPending()` inside `PrimaryContentRegion`. A primary view
must demand-load anything it awaits, or it would wait on its own readiness.
This barrier schedules optional work; it never waits for all resources.
Deferred chrome (top bar, footer, login gate) waits on it through
`useAfterPrimaryContent`; only identity and content reads may hold it.

The inventory is split by when a read is useful:

| Resources | Initial scheduling |
|-----------|--------------------|
| `RuntimeInfo`, `CloudStatus`, `Capabilities`, `Projects`, `AssetCatalog`, `Bookmarks`, `RagIndexes`, `Activities`, `IndexActivity` | Listed in `startupLazyAssets`; prefetched after primary readiness |
| `IndexStatus`, `AssetStats`, `DiscoveredProjects` | Startup prefetch adds global footer status, current/default scoped status and counts, and discovery for the known current node |
| `CapabilitySummary` | Seeded from available bootstrap/info data; demanded by the capabilities view or SDK access |
| `ProjectResources`, `Skills`, `FavoriteSummaries` | Demanded for the selected node/project or requested favorites |
| `Connections`, `LlmFunding`, `GitRepos`, `GitBranches`, `GitInvitations` | Demanded by their opened surfaces or SDK access |

Startup never scans every project's resources. Hub-only runtime guards skip
unsupported desktop reads. Keys include the SDK authentication scope and
normalized parameters, so node/project/filter/provider variants remain
separate. The SDK instance owns its query client. An identity change cancels
cached reads, aborts requests that support the scope signal, clears lazy
entries/subscriptions and rejects late results; the entity query store also
rejects hydration from an older identity.
Unmounting one consumer does not cancel a read shared with another.

This cache owns read lifecycles, not entity identity or editor state.
Unscoped Project/Bookmark/RagIndex collections retain canonical `dataManager`
entities and live query membership. Parameterized entity queries retain their
existing watch lifecycle. Cloud, capability and activity managers continue to
own their live projections. Activity and deferred-info hydration preserve
their guards against older snapshots replacing newer state. Editable buffers,
commands and continuous streams keep their existing owners.

Performance marks `lazy:<asset>:start` / `lazy:<asset>:settled` and
`ui:primary:ready` expose the scheduling boundary alongside the SDK marks.

## 8. Validation

Validation used the full application with a copied database of about 1,260
projects and the requested Markdown document route, served from an isolated
instance. Measured request times include body transfer. The initial backend
split reduced bootstrap itself:

| Metric | Before | After |
|--------|--------|-------|
| HTTP bootstrap cache hit | 267–269ms | 14–17ms |
| HTTP bootstrap cache miss | 843ms | 25–26ms |
| First HTTP request after listening | — | 17ms |
| Chromium bootstrap, 13 loads including expiry | — | median 15.4ms; maximum 30.8ms |

After separating core SDK initialization, warm document readiness still had
a **1,843.9ms median**: the mounted UI's collection/catalog/index request burst
queued the document's record-reference request for about 1.51 seconds. Moving
that burst behind primary content readiness produced the following production
build measurements with Chrome 152 and Python 3.13:

| Metric | Five warm loads: median (range) | Fresh browser profile |
|--------|--------------------------------|-----------------------|
| Bootstrap request | 20.4ms (14.9–35.4ms) | 32.2ms |
| Required SDK initialization, including bootstrap | 29.3ms (23.4–53.2ms) | 45.1ms |
| Navigation to SDK ready | 64.8ms (58.9–90.9ms) | 353.7ms |
| Document text ready | 364.6ms (356.6–385.6ms) | 879.7ms |
| Largest contentful paint | 372ms (364–420ms) | 896ms |

One warm load expired both backend caches. A separate HTTP-cache-disabled
navigation reached document readiness in 491.2ms. Fresh browser profile does
not imply cold backend or OS caches. Twelve direct HTTP requests after the
isolated server started measured first bootstrap at 30.5ms, warm requests at
12.6–23.2ms and expired-cache requests at 30.2–40.3ms.

All seven browser traces placed optional catalog, status/counts, info, cloud,
capability, activity-status and project-discovery requests after
`ui:primary:ready`. Held metadata still allowed editing; releasing it preserved
the editor DOM and typed text. Metadata 503s left the document usable, and the
Advanced view's local index/catalog retries recovered without remounting it.
No unhandled browser errors occurred. The focused regression runs passed
111 UI tests and 48 backend tests, plus TypeScript checks and a production
build with compiled translation catalogs.

These measurements used an immutable build on port 9017 and copied data; the
original service on port 9007 was not replaced. Earlier captures during heavy
shared-machine contention included document outliers around 4.8–5.6 seconds
and bootstrap outliers of 227ms and 1,658ms. The 100ms bootstrap budget is not
an unconditional guarantee under resource contention. Background discovery
still consumes resources after content is usable.
