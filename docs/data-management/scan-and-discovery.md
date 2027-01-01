---
id: 56fb0e59-2f93-57c1-bec9-49a18b3151c5
---

# Scan and Discovery

This document describes the discovery mechanisms used throughout `flow_sdk` to locate, load, and index records from disk. The current model is a single **DFS walker** — `FSIndexer` (`flow_sdk/fs_store/indexer/index_function.py`) — that starts from a small set of roots, fans out through transient *waypoint* types, and dispatches per-type parser, identity, and freshness slots declared in `flow_sdk/schema/type_info/<type>_info.py`. It also covers Claude/Codex session lookup helpers, `RecordQuery` filtering, the scan/index HTTP actions, and error-record handling.

> **Disk is the source of truth.** Records are scanned from disk; the Entity/DB layer is a queryable index that can be deleted and rebuilt from disk without data loss. See `docs/CLAUDE.md`.

> **Indexing is explicit-action only, with one opt-out exception.** A scan or index pass runs only when something explicitly requests it: a user clicking "reindex" in the UI (`POST /fs-records/index`), a scan/resource action, or a narrow self-heal that fires *only* when the caller passes an explicit `?hint_path=` (`_try_self_heal_missing_entity`, `flow_sdk/server/routes/graph.py`). It is still **never** triggered from mount, focus, an interval, or the bootstrap request; read-only `index-status` is the only thing the bootstrap path touches.
>
> The exception is **auto-index on project selection** (`preferences.auto_index.*`, on by default) — see [When Does Indexing Run](#when-does-indexing-run). It is a deliberate reversal of the original no-auto-walk rule (`feedback_no_auto_indexing.md`), taken because a never-indexed project presents as a permanently empty Assets menu with no signal telling the user to act. Everything the old rule protected still holds: the run is scoped to the one project, gated behind a preference the user can switch off, never walks a protected folder without consent, and never sweeps orphans.

---

## The Walk: `FSIndexer`

**Source:** `flow_sdk/fs_store/indexer/index_function.py`

`FSIndexer` is a depth-first walker over `FSRef` nodes. Each `FSRef` carries a `record_type` discriminator (a `RecordType` / `EntityType` value). The walker maintains a stack of nodes; for each node it looks up the **walker functions** registered against that node's type and runs them, each of which returns a list of child `FSRef`s that are pushed back onto the stack.

```python
class FSIndexer:
    def __init__(self, roots: list[FSRef] | None = None) -> None:
        self._roots = list(roots) if roots is not None else []
        self._functions: dict[RecordType, list[tuple[IndexerFunc, RecordType | None]]] = {}

    def add_function(self, record_type, fn, output_type=None) -> None: ...
    def add_root(self, node) -> None: ...

    async def scan(self, opts=None) -> list[FSRef]: ...   # discover refs only
    async def index(self, opts=None) -> IndexResult: ...  # discover + parse + persist
```

Two public coroutines:

| Method | Purpose |
|---|---|
| `scan(opts)` | DFS over the roots; returns the flat list of visited `FSRef`s. No payload parse and no DB write. Callers that project scan results resolve identity through `TypeInfo`, which may persist a missing portable id. |
| `index(opts)` | Runs `scan()`, then for each visited ref whose type declares a `from_disk_fn`, parses it into `FSRecord`s and persists them (`rec.sync_to_db(...)`) plus an FTS upsert. Returns an `IndexResult`. |

`IndexerOptions` (frozen dataclass) controls a run: `verbose`, `limit`, `limit_per_type`, `include_temp`, `types` (index filter), `roots` (per-call root override), `force` (bypass skip-fresh), `gitignore`, `project_id`, `orphan_action`, `dedup_on_adopt` (arms the same-path duplicate sweep), `scope_filter`, `orphan_roots` (act only on orphans whose source lies under these folders), and `on_progress`.

### Roots

**Source:** `flow_sdk/fs_store/indexer/roots.py`

`default_roots()` returns up to three canonical roots plus any env-supplied extras:

| Root | `record_type` | Path | Scope |
|---|---|---|---|
| User home | `USER_HOME_FOLDER` | `InstanceSettings.user_home` (`~`; sandboxed in test mode) | `user` |
| Project cwd | `CWD_ROOT` | `Path.cwd()` — **only** when cwd is not the user's home dir (or an ancestor of it) **and** the special-folder gate answers `WALK` for it (`indexing_decision(cwd, foreground=False)`) | `project` |
| System root | `SYSTEM_ROOT` | `flowpad_assistant_project_root()` (if it exists) | `system` |

`CWD_ROOT` is deliberately skipped when `cwd` is `$HOME` or an ancestor of it (`is_home_or_ancestor`; the desktop app can launch the backend with `cwd=$HOME`): treating `$HOME` as a project root would make `project_folder_walker_fn` recurse the entire home tree and trip macOS TCC prompts. It is also skipped when the cwd sits inside a protected folder whose consent state is not `allow` — `default_roots()` is a pure decision and never queues a consent request; that is owned by the request-time `_resolve_scoped_roots`. Env vars `FLOWPAD_DOC_DIRS` / `FLOWPAD_PLAN_DIRS` / `FLOWPAD_SKILL_DIRS` / `FLOWPAD_AGENT_DIRS` add extra roots, tagged `CWD_ROOT` with `scope="user"`.

`classify_path(path)` is the inverse: it classifies a path back into `"system"` / `"user"` / `"project"` / `None`, used by HTTP create handlers to stamp scope at create time so POST-created records match indexer-discovered ones.

### Transient waypoint types

**Source:** `flow_sdk/schema/types.py` (lines ~148–152)

These types are **fan-out scaffolding** — they are never persisted as records. They exist only so the walker can reach indexable children:

```python
USER_HOME_FOLDER = "user_home_folder"
REAL_PROJECT_CWD = "real_project_cwd"
SYSTEM_ROOT = "system_root"
CWD_ROOT = "cwd_root"
FOLDER = "folder"
```

`PROJECT` (`~/.claude/projects/<encoded>` dirs) and `REAL_PROJECT_CWD` (the decoded real cwd) are *also* expansion nodes — they materialize as records (PROJECT) and/or fan out to children. In `index_function.py`, the set `_PROGRESS_HIDDEN_TYPES = {USER_HOME_FOLDER, SYSTEM_ROOT, REAL_PROJECT_CWD, CWD_ROOT, PROJECT, FOLDER}` filters these out of the progress table so the user sees only types they recognize (presentation-only; per-type accumulators still include them).

### Walker registration graph

**Source:** `flow_sdk/fs_store/indexer/builtin.py` (`build_default_indexer()`)

Walker functions live in `flow_sdk/fs_store/indexer/functions/*.py` and are wired to input types in `build_default_indexer()`. Each `add_function(input_type, fn, output_type)` registers an edge `input_type → output_type`. Examples (abridged):

```python
# USER_HOME_FOLDER expanders
idx.add_function(RecordType.USER_HOME_FOLDER, claude_projects_fn, RecordType.PROJECT)
idx.add_function(RecordType.USER_HOME_FOLDER, claude_hook_files_fn, RecordType.CLAUDE_HOOK_SOURCE)
...
# PROJECT (encoded ~/.claude/projects/<dir>) expanders
idx.add_function(RecordType.PROJECT, claude_sessions_fn, RecordType.CLAUDE_SESSION)
idx.add_function(RecordType.PROJECT, claude_memory_fn,   RecordType.CLAUDE_MEMORY)
# REAL_PROJECT_CWD expanders
idx.add_function(RecordType.REAL_PROJECT_CWD, claude_md_in_project_root_fn, RecordType.CLAUDE_MD)
idx.add_function(RecordType.REAL_PROJECT_CWD, project_folder_walker_fn, RecordType.FOLDER)
...
# Repo assets (agentic-assets/<type>/…): ONE multi-output walker per scope root
repo_output_types = frozenset(RecordType(type_name) for type_name in SchemaRegistry.get_repo_types())
for _root in (RecordType.USER_HOME_FOLDER, RecordType.REAL_PROJECT_CWD, RecordType.SYSTEM_ROOT, RecordType.CWD_ROOT):
    idx.add_function(_root, repo_assets_fn, repo_output_types)
# FOLDER (transient scaffold) expanders
idx.add_function(RecordType.FOLDER, markdown_in_folder_fn, RecordType.MARKDOWN)
# Declared walks: every type carrying TypeInfo.walk (skill, spreadsheet, subagent,
# command, plan, claude_rules, todo_file, …) is scanned by the ONE generic walker,
# registered on each root its Walk names.
for type_name in SchemaRegistry.get_all_types():
    info = SchemaRegistry.get(type_name)
    if info is None or not info.walk:
        continue
    walker = layout_walker(info)
    for root in walk_roots(info):
        idx.add_function(root, walker, RecordType(info.type_name))
# Stage-2 into-file walks
idx.add_function(RecordType.CLAUDE_HOOK_SOURCE, hooks_in_settings_fn,  RecordType.CLAUDE_HOOK)
idx.add_function(RecordType.MCP_SERVER_SOURCE,  mcp_servers_in_file_fn, RecordType.MCP_SERVER)
```

`output_type` accepts a single `RecordType` or a collection of them (normalized to a `frozenset`); `None` means "unknown" and disables type-gated pruning for the whole indexer.

Notable structural facts:

- **Two-stage into-file walks.** Hooks and MCP servers are discovered in two steps: `<root> → *_SOURCE` (one FSRef per `settings.json` / `.mcp.json`-like file), then `*_SOURCE → leaf` (one FSRef per entry, each carrying a distinct RFC-6901 `json_path` so fragment records sharing one file are not collapsed by the DFS dedup key `(path, record_type, json_path)`).
- **There is no project-cwd walker** (the unregistered `real_project_cwd_fn` was deleted). Project-cwd fan-out used to be implicit (any user-home scan silently walked every project tree). Project-cwd roots are now contributed explicitly by the scope filter via `_resolve_scoped_roots` — callers wanting all projects pass a `ScopeFilter` from `get_all_scope_filter()`.
- **A project root can be read-only.** `_resolve_scoped_roots` stamps `read_only` on a root whose mount is in `Folder.borrowed_checkout_paths()` — someone else's repo, which the walk must not write identity into (why, and who else asks: [fs-ref.md](../fs-ref.md)). The set is fetched once per scan, not per root; `read_only` then propagates down the parent chain.
- **Codex projects** are consolidated into `RecordType.PROJECT` (`codex_projects_fn` is annotated `PROJECT`); `CODEX_PROJECT` is a deprecated alias that no walker emits, so it is not in `indexable_types()`.
- **Repo assets have exactly one walker.** `repo_assets_fn` (`functions/repo_assets.py`) recurses the `agentic-assets/<type>/<name>` hierarchy (children nest in an asset's own `agentic-assets/` subfolder) and is the ONLY discovery path for every flowpad-native asset — `task`, `spec`, `deck`, `deck_template`, `dataset`, `data_driver`, `chart`, `spreadsheet`, `journey`, `graph_workflow`, `agent`, `agent_trace`, `prompt`, `plan`, `mcp`, `micro_app`, `helpdesk`, the two report types, and installed (received) `claude_session` / `codex_session` / `copilot_session` transcripts. A new repo type enrolls by declaring `asset_class="repo"` on its `TypeInfo`; nothing in `build_default_indexer()` changes. Its output set is `SchemaRegistry.get_repo_types()`, so typed scans stay prunable.

### Type-gating the dispatch

When `opts.types` is set, `scan()` computes the reverse-reachability closure (`_compute_needed_output_types`, BFS over reversed edges) of output types whose walk transitively produces a requested type. A walker function whose `output_type` isn't in that closure is skipped — e.g. a `?type=claude_session` scan skips `project_folder_walker_fn` (FOLDER) since no chain leads from FOLDER to CLAUDE_SESSION. (A `?type=skill` scan does NOT skip it: skill declares a `Walk(roots=("folder",), anywhere=True)`.) Functions registered with `output_type=None` disable the skip (legacy safe default).

### Chunked / threaded DFS

Walkers are typically synchronous file I/O. `scan()` runs them in chunks of `_SCAN_CHUNK_NODES = 256` node-visits per `asyncio.to_thread` round-trip, yielding the event loop between chunks so progress emits and concurrent requests stay responsive. Async walkers (rare) are detected via `_is_async_walker` and awaited on the main loop.

### Out-of-process discovery (`SubprocessScanIndexer`)

`preferences.auto_index.index_function = subprocess` (the default) swaps in `SubprocessScanIndexer`, which overrides **only** `scan()`. `index()` is inherited verbatim, so the per-record loop and every SQLite write stay in the server process.

The boundary is deliberately drawn there rather than around the whole run: SQLite serializes writers regardless of which process issues them, so moving the writes off-process buys no write throughput while losing the `_session_ctx` contextvar handshake, `record_sync_guard`, the `_COMPUTE_ACTIVITIES` single-flight gate, and `_DB_LIFECYCLE_LOCK` — and it would break the rule stated in `graph_workflow_manager/function_runner.py` that *a subprocess must never open the instance DB directly*. The walk is GIL-bound CPU plus filesystem I/O with no DB at all, which is the part a separate process actually parallelizes.

Wire protocol: `flow_sdk/fs_store/indexer/ndjson_stream.py`, The child (`python -m flow_sdk.fs_store.indexer.scan_child`) takes one JSON request on stdin — roots, options, and the parent's **effective** records/data roots, which it adopts rather than re-deriving — and emits NDJSON candidates, progress snapshots, and one terminal `{"result": …}` line.

Two details are load-bearing:

* **Candidates carry their parent link** (`parent_i` / `parent_ref`), not just resolved `scope` / `project_id` / `read_only`. `index()` derives a record's enclosure `parent_type_id` from `ref._parent` directly (`ref_typeid(getattr(ref, "_parent", None))`), so a purely flattened candidate silently unparents every received asset.
* **The terminal result line is a safety mechanism.** Without it a child killed mid-stream is indistinguishable from a clean scan, and a truncated candidate set reaching `index()` would let the orphan sweep delete every record the child never emitted. Its absence is a hard failure.

Any failure — spawn error, bad JSON, missing result line, non-zero exit — logs one warning and falls back to the in-process walk. A spawn/interpreter failure (`OSError`/`ValueError`) additionally latches `_CHILD_UNAVAILABLE` for the rest of the process so every later scan does not pay a doomed spawn; `reset_shared_indexer()` clears the latch. The child constructs a plain `FSIndexer` and loads the shared `register_discovery_functions()` walker graph plus declarative type metadata. It does not load entity classes, database parsers, post-sync observers, or the HTTP server; those remain in the parent’s `register_default_functions()` setup. This avoids paying application startup on every scan while preserving the same candidate set. Interpreter startup still makes `thread` cheaper for small projects; `subprocess` buys isolation and GIL-free parallelism on large trees.

The mode is resolved by `selected_scan_mode()` (`builtin.py`): env `FLOWPAD_INDEX_SCAN_MODE` > `preferences.auto_index.index_function` > `subprocess`. It applies **only to the auto-index path** — `get_auto_scan_indexer()` builds a `SubprocessScanIndexer` when the mode is `subprocess`, while `get_shared_indexer()` (a manual "Index" click, every other caller) always stays the in-process `FSIndexer`, so an auto-index preference never silently changes how a user-initiated index walks the disk.

### Rust backend — one switch (`diskio`)

`FLOWPAD_DISKIO_BACKEND=rust` (or the preference `preferences.advanced.diskio_backend`; default
`python`) is the ONE switch between the Python and the Rust implementation of the heavy disk
work. It is read on every scan, so flipping it needs no restart, and `build_default_indexer()`
returns the same `FSIndexer` either way.

With `rust`, `project_folder_walker_fn` asks the `diskio` stage-1 scan
(`flow_sdk/diskio/stage1.py::scan_stage1`) for the whole project in one request: the vendored
`flowpad-diskio-scan` binary walks the tree under the same gitignore policy and runs every
folder-rooted declared scan, and each `FOLDER` ref carries the candidates found in it, which
`layout_walker` reads instead of scanning the folder again. Everything else — scope and
project stamping, the into-file walkers, the markdown rule, identity, parsing, every DB write —
is unchanged Python.

The stream must end in a `diskio.stream_end` line whose per-kind counts equal the lines
received. A missing terminal, a count mismatch, a non-zero exit or an unreadable line voids the
stream and that one scan is re-run on Python; a missing binary (Linux today) or one built for
another contract version fails open to Python with one warning and nothing is spawned. The
refs are identical on both backends (`tests/unit/diskio/test_rust_scan.py`). Interfaces,
rules and the pieces that stay Python: [diskio.md](diskio.md); measured numbers:
[diskio-benchmarks.md](diskio-benchmarks.md).

---

## Per-type Dispatch Slots: parsing, identity, and freshness

**Source:** `flow_sdk/schema/type_info/<type>_info.py` (`TypeInfo` declarations; `flow_sdk/schema/type_info/__init__.py` holds `register_all()`), registered into `SchemaRegistry` (`flow_sdk/fs_store/schema_registry.py`, `TypeInfo`).

Per-type metadata is authored as a `TypeInfo` instance in `flow_sdk/schema/type_info/<type>_info.py`. `register_all()` imports every sibling module and registers each into `SchemaRegistry`. (Per `project_typeinfo_registration_chokepoint.md`, `build_default_indexer()` is the chokepoint that guarantees the registry is fully populated — it imports `indexer.registrations`, which calls `register_all()`.)

The dispatch callables:

| Slot | Signature | Role |
|---|---|---|
| `from_disk_fn` | `(FSRef, resolved_id) -> list[FSRecord]` (sync or async) | Parse payload using the identity resolved once by the caller. Defaults to the generic `spec_extractor(type_name)` for any type with an `asset_spec` that is not `db_only` (`SchemaRegistry.register` fills it post-merge). |
| `identity_carrier` | `Frontmatter` / `Sidecar` / `JsonRoot` / `Derived` | WHERE the id lives (markdown frontmatter `id:` / `<folder>/.flow/capsules/identity.json` / a report's JSON root / derived from the source). The carrier only locates, reads and stamps. |
| `identity_key_fn` / `id_stable_key_fn` / `id_namespace` | `(FSRef) -> str`, `(FSRef) -> str`, `UUID` | Optional deterministic v5 identity. `identity_key_fn` is the preferred form — the key text becomes `f"{type}:{identity_key_fn(ref)}"`; `id_stable_key_fn` is the escape hatch for a different key shape and wins when both are set (`TypeInfo.stable_key_for`). `id_namespace` defaults to `NAMESPACE_URL`. |
| `asset_hash_fn` | `(...) -> str` | Content hash for the type's primary asset (used by skip-fresh / sentinel logic). |
| `post_sync_fn` | hook | Post-sync side effects. |
| `default_body_fn` | hook | Default-body writer for a type with no `asset_spec` (`dynamic_workflow`) on create. |

Discovery itself is one slot: `walk`. `skill_type_info.py` declares two walks — the
harness dot-dirs at the scope roots, and the folder-wide sweep that finds a `SKILL.md`
folder anywhere in a project:

```python
    walk=(                                          # discovery: the generic layout_walker
        Walk(roots=("user_home_folder", "real_project_cwd", "cwd_root", "system_root")),
        Walk(roots=("folder",), anywhere=True),     # a SKILL.md folder anywhere in a project
    ),
```

The rest of that declaration — placement, shape, serialization and the reception seams —
is annotated field by field in
[the schema registry's `SKILL` example](schema-registry.md#registration).

### `index()` per-record loop

For each visited ref of a type that has a `from_disk_fn`:

1. **Resolve id** via `reconcile(info, layout, owner_row, live_ids, write=...)` (`flow_sdk/fs_store/indexer/reconcile.py`) — ONE call, never a read-then-mint pair (`owner_row` comes from the `PathOwnerIndex` built off the same per-type preload that feeds skip-fresh; `live_ids` is that type's preloaded DB id set; `write` is `False` for a read-only root or a git-tracked source). The order is carrier → the row that already owns this path → `TypeInfo.mint`. A read-then-mint pair forks the entity whenever a full-content rewrite has wiped the carrier, so it is banned by an AST lint. Existing valid carrier ids are never rewritten. A missing portable id is minted as v4 and stamped; deterministic/provider types mint configured v5 identities. A foreign id (invalid v4/v5, or a retired form left for `migration_2026_09_identity_live_forms.py`) is not adoptable: it is logged as a `foreign_id` scan issue and the asset indexes under a stable v5 per the entity-id policy. Record the resolved id in `seen_ids` *before* any skip/index decision so a fresh-skip is not later misclassified as an orphan.
2. **Resolve live occurrences** across the complete candidate set before parsing. `resolve_asset_collisions()` groups canonical filesystem paths by `type+id` and chooses one primary deterministically: earliest Git introduction commit, then trusted filesystem birth time (`st_birthtime`, never `ctime`), then persisted `first_seen_at`, then canonical path. Git is probed only for groups with multiple live paths and failures fall through to the next rank. Every losing path is warned and skipped; no source bytes, capsules, or ids are rewritten.
3. **Skip-fresh** (unless `opts.force`): a probe `FSRecord` reads its own on-disk `.hash` sentinel and the preloaded DB id set confirms that the indexed row still exists. If both are fresh, increment `skipped` and continue.
4. **Parse + persist**: call `from_disk_fn(ref, resolved_id)` (awaited or via `to_thread`); the parser constructs the top-level record with that id. Stamp walk-time `scope`/`project_id`, sync, then write the hash after the DB batch commits.

The whole loop runs inside **one DB session** but commits in **bounded batches** (`_INDEX_COMMIT_BATCH = 50`). The engine issues `BEGIN IMMEDIATE` per transaction; a single session spanning the whole scan would hold the SQLite writer lock for seconds/minutes and starve concurrent requests (`database is locked`). Per-batch commits release the lock between batches. This is a contention fix, not a `busy_timeout`/retry change. (See `project_indexer_db_lock_contention.md`.)

Before each record (and each collision reflection) the loop also hands the writer lock to a writer queued in `BEGIN IMMEDIATE`, so a queued save waits for at most the record in hand (`tests/unit/test_fs_store/test_indexer_yields_writer_lock.py`; mechanism in [database.md](database.md#begin-immediate--live)).

### Filesystem occurrence projection

Collision state describes what is live on the filesystem, not an alternate
identity store. Each decision records `AssetOccurrence(path, first_seen_at)` in
primary-first order. A narrowed discovery pass retains a previously observed
out-of-scope path only when it still exists and a read-only identity check still
resolves it to the same `type+id`; deleted or re-keyed paths are pruned.

The winning path is the only occurrence parsed and synchronized. Losing paths
remain byte-identical and keep their existing ids, so indexing never resolves a
copy conflict by mutating user assets. Per-type and total index results report
`duplicate_groups` and `duplicate_occurrences`, and each group is warned once
per run.

### Orphan handling

After the index loop, orphans are detected **entirely on-disk** (zero DB reads):

```
orphan_ids = (records_dir_ids | db_row_ids) - seen_ids
```

A record is an orphan iff its Layer-1 source is gone — or a `.flowignore` now excludes it, which takes it out of the index the way a deletion does. `OrphanAction` controls the response:

| Action | Effect |
|---|---|
| `INDEX` (default) | Count only; remove nothing (historical no-op). |
| `IGNORE` | Remove the DB row + FTS entry; keep the on-disk record dir (tombstone). |
| `DELETE` | Remove DB row + FTS entry **and** `rmtree` the record dir. |

Orphan detection is constrained to `indexable_types()` (`_resolve_orphan_filter_types`) — derived from the walker graph, so every walked type (including the repo-asset types `agent_trace`, `data_driver`, `graph_workflow`, `credential`, `helpdesk`, `journey`, `mcp`, `prompt`, `workflow_run`) is swept — so runtime-only types with DB rows but no walker (e.g. `conversation`, `flow_message`, `annotation`, `compute_node`, `invitation`) are never flagged as orphan en masse. A destructive action on a *narrowed* walk (`opts.roots` set) without a `scope_filter` is refused and falls back to `INDEX` — cross-scope references would otherwise be misclassified.

---

## Claude / Codex Session Lookup

**Source:** `flow_sdk/fs_store/indexer/functions/claude_sessions.py` (+ `codex_sessions.py`, `_claude_session_stats.py`)

Claude sessions live at `~/.claude/projects/<encoded-cwd>/<session-id>.jsonl` (the encoded dir name is the absolute cwd with `/` replaced by `-`). During a full walk they are reached via `claude_sessions_fn` registered on `PROJECT`.

Direct lookup helpers (used by scan actions and session resolution):

| Helper | Behavior |
|---|---|
| `get_claude_session(uid, project=None)` | O(1) fast path when `project` is given (`projects/<encoded>/<uid>.jsonl`); else scans project dirs until first match. Returns an `FSRecord` or `None`. |
| `discover_claude_session_paths_iter(limit=None)` | Yields session JSONL paths under `~/.claude/projects/<encoded>/*.jsonl`. |
| `extract_claude_session(ref)` / `extract_claude_session_from_path(path)` | The `from_disk_fn` parser — builds the session `FSRecord`. |
| `claude_session_is_active(rec)` / `claude_session_status(rec)` | mtime-based activeness / `WorkerStatus` derivation. |

`get_codex_session(uid)` is the Codex counterpart. `scan_actions.py`'s `_resolve_session_record(session_id, hint)` tries Claude first then Codex (or the hinted backend) via these helpers.

Per-session stats (`_claude_session_stats.py::_parse_jsonl_stats`) parse the JSONL to count user/assistant messages, estimate cost, and read mtime for `modified_at`.

> **Schema drift caveat:** Claude transcript event schemas change between CLI versions. When sessions render as raw UUIDs instead of titles, check for new event types in the session parsers (see `project_claude_transcript_format_drift.md`).

---

## `RecordQuery` — Filtering, Sorting, and Pagination

**Source:** `flow_sdk/fs_store/record_query.py`

`RecordQuery` is a dataclass encapsulating filter criteria, sort order, and pagination. It operates on any iterable of `Record`/`FSRecord` objects.

### Fields

All filter fields default to `None` ("no constraint"); active constraints are AND-ed.

| Field | Type | Description |
|---|---|---|
| `ids` | `list[str] \| None` | Include only records whose `id` is in this list |
| `types` | `list[str] \| None` | Include only records whose `type` is in this list |
| `status` | `str \| list[str] \| None` | Match record status; string = exact, list = any-of |
| `created_after` / `created_before` | `datetime \| None` | `created_at` range bounds |
| `modified_after` / `modified_before` | `datetime \| None` | `modified_at` range bounds |
| `parent_id` | `str \| None` | Match `parent_ref.id` |
| `child_filter` | `RecordQuery \| None` | Declared for recursive composition (not evaluated by `matches` directly) |
| `predicate` | `Callable[[Record], bool] \| None` | Arbitrary caller-supplied logic |
| `field_predicates` | `dict[str, Any] \| None` | Match arbitrary record attrs by exact equality |
| `scope` | `Scope \| None` | Match `record.scope` (value-coerced) |
| `sort_by` | `str \| None` | Attribute to sort by (`"created_at"`, `"modified_at"`, `"name"`, …) |
| `sort_desc` | `bool` (default `True`) | Descending when `True` |
| `offset` | `int` (default `0`) | Records to skip after filter+sort |
| `limit` | `int \| None` | Max records returned |

### `matches()` and `apply()`

`matches(record)` runs each active constraint:

- `ids` compares against `record.id`.
- `status` coerces `record.status` to a string (`""` if unset, so `status=""` matches statusless records).
- Date constraints fail for `created_at`/`modified_at = None` (treated as non-matching, not "unknown").
- `parent_id` requires a non-`None` `parent_ref` whose `.id` matches.
- `scope` is value-coerced on both sides; `field_predicates` checks attr equality.

`apply(records)` filters via `matches`, sorts (records whose sort attr is `None` get key `(1, "")`, pushing them to the end regardless of direction), then paginates `offset` → `limit`. `to_provider_params()` serializes the query into a pushdown-safe dict for external providers.

### Usage Example

```python
from datetime import datetime, timezone
from flow_sdk.fs_store.record_query import RecordQuery

q = RecordQuery(
    types=["claude_session"],
    modified_after=datetime(2026, 1, 1, tzinfo=timezone.utc),
    sort_by="modified_at",
    sort_desc=True,
    limit=20,
)
recent = q.apply(all_sessions)
```

---

## `SchemaRegistry` — Type Registry + Scan/Index Logging

**Source:** `flow_sdk/fs_store/schema_registry.py`

`SchemaRegistry` is the single source of truth for types: every type name registers there (via `register_all()` / `Entity.__init_subclass__`). It does **not** orchestrate the walk anymore — there is no `SchemaRegistry.discover()` / `incremental()` / `rebuild_index()`. The walk is `FSIndexer`. The registry's surviving roles:

- **Type metadata lookup:** `get(type)`, `get_icon`, `is_browseable`, `is_creatable`, `is_api_visible`, `is_indexed_by_default`, `get_entity_cls`, `get_subtypes`, etc.
- **Default index types:** `get_default_index_types()` returns the types registered with `indexed_by_default=True` (accumulated in `_default_index_types` as declared `TypeInfo`s register), falling back to the hardcoded `_BUILTIN_DEFAULT_TYPES` only when that list is empty:

  ```python
  _BUILTIN_DEFAULT_TYPES = [
      SKILL, SUBAGENT, AGENT, TASK, MARKDOWN, PLAN,
      CLAUDE_MD, CLAUDE_MEMORY, CLAUDE_RULES, CLAUDE_HOOK, COMMAND,
  ]
  ```

  This list is only the bootstrap fallback; `tests/unit/test_indexable_types.py` asserts every default-indexed type is in the derived `indexable_types()` set. Runtime-only types (`BOOKMARK`, `ANNOTATION`, `AGENTIC_PROCESS`, `RECORD_ERROR`, `CLAUDE_ERROR`) are intentionally excluded.
- **Scan/index logging** (`flow_sdk/fs_store/indexer/index_log.py`, not the registry): `append_scan(...)`, `append_index(...)`, `get_last_scan_at(type)`, `get_last_index_at(type)`.
- **Index status:** `await get_index_status(...)` → `IndexStatus` (`never_indexed`, `last_indexed_at`, `stale`, `per_type` with entity counts).
- **Index clearing:** `await clear_index(types)` deletes FTS entries + entities for the given types (or all).

---

## When Does Indexing Run

There is **no filesystem-watcher-triggered indexer walk** — a file changing on disk does not start a scan. Indexing runs only on these paths:

| Trigger | What runs | Source |
|---|---|---|
| **Explicit request** (UI refresh button, `flow record index`, API call) | `FSIndexer.index()` via `POST /fs-records/index` and the sibling scan endpoints below | `flow_sdk/builtin/faas/fs_records_actions.py` |
| **Server startup** (once per process, detached background task) | System content only: system projects, their markdown docs, and the SDK-shipped assistant assets (hash-gated, skipped if another index is running). Never inline in the bootstrap request. | `flow_sdk/server/app.py` (`_start_system_content_index`) → `flow_sdk/server/routes/bootstrap.py` (`index_system_content`) |
| **GET-time lazy refresh** (per entity) | If the record's `index_required` says the source changed, re-run `sync_to_db()` + stamp the sentinel — one record, no walk | `Entity.check_and_refresh_record()` (`flow_sdk/core/entity/entity_model.py`) |
| **404 self-heal** (dock loader) | One file, no walk: when a navigation carries `?hint_path=` for an entity the DB doesn't have, the asset at that path is indexed if it is the one asked for | `_try_self_heal_missing_entity` (`flow_sdk/server/routes/graph.py`; also invoked from `flow_sdk/server/middleware/request_transaction_middleware.py`) → `resolve_asset` / `ensure_entity` (`flow_sdk/fs_store/resolve.py`) |
| **Resource-browser scans** | Read-only `FSIndexer.scan()` projections (no DB writes) | `flow_sdk/builtin/faas/scan_indexer.py` |
| **Project selection / creation** (opt-out, `preferences.auto_index.*`) | A project-scoped `index()` when the user enters a project, so its assets are present without a manual run. Detached from the `activate` / `save` response (`schedule_auto_index`, `flow_sdk/builtin/project.py`); silently skips when another index holds the activity; never mints a compute node (`ComputeNode.get_local(create=False)`) | `flow_sdk/fs_store/indexer/auto_index.py` → `FsRecordsActionsMixin._auto_index_project` (`flow_sdk/builtin/faas/fs_records_actions.py`, on the ComputeNode) |

Auto-indexing on project selection is **on by default** and controlled by the four
`preferences.auto_index.*` keys (the "Auto Index" preferences tab):

| Key | Values | Default |
|---|---|---|
| `enabled` | bool | `true` |
| `index_type` | `fast` (skip-fresh delta) \| `full` (`force=true`) | `fast` |
| `index_trigger` | `project_create` \| `first_selection` \| `every_selection` | `every_selection` |
| `index_function` | `subprocess` \| `thread` | `subprocess` |

A *selection* is every switch into a project, and app startup too: restoring the last
project on load funnels through the same `setContextEntityTypeId` → `project.activate`.
The run is detached and skip-fresh, so with `every_selection` a `git pull`'s new assets
land on the next open or switch without the user asking.

`first_selection` is tracked by an `auto_index_at` marker in the project record's shadow
`metadata.json` — deliberately **not** `indexed_at` (project create stamps that sentinel,
so it is non-null from birth) and not `last_active_at` (its writer overwrites the prior
value before returning). The marker is stamped only once the index activity is actually
held, so a run skipped for contention does not consume a project's one first-selection
chance.

Everything else still requires an explicit click. Two invariants the auto path must keep:
it always resolves roots with `foreground=False`, so a protected-folder project is gated
and an in-app consent request is queued rather than tripping an OS dialog on a plain
project switch; and it always runs with `orphan_action=INDEX` (count-only), so an
automatic run can never delete records.

## Scan & Index API Endpoints

### fs-records actions (ComputeNode)

**Source:** `flow_sdk/builtin/faas/fs_records_actions.py` (`FsRecordsActionsMixin`)

| Method | Endpoint | Handler | Description |
|---|---|---|---|
| `GET` | `/fs-records/scan[?type=X]` | `_handle_fs_records_scan` | `FSIndexer.scan()`; aggregate stats or per-type list |
| `POST` | `/fs-records/index[?type=X&rebuild=&force=&user=&projects=&orphan_action=]` | `_handle_fs_records_index` | `FSIndexer.index()`; index all / one type / rebuild / scoped |
| `GET` | `/fs-records/index-status[?user=&projects=]` | `_handle_fs_records_index_status` | Read-only status (no walk) |
| `GET` | `/fs-records/asset-stats[?user=&projects=]` | `_handle_fs_records_asset_stats` | Live per-type asset counts for a scope (`AssetStats`; counts only, no freshness) |
| `DELETE` | `/fs-records/index` | `_handle_fs_records_index_clear` | Clear the index |

### Resolve — one path, one asset

`GET /api/v1/assets/resolve?path=<abs path>` (`flow_sdk/server/routes/assets.py`) is THE interactive path → asset resolver; the client sends a path and nothing else. `resolve_asset(path, *, write, type_name=None, owner_id=None, strict=False)` in `flow_sdk/fs_store/resolve.py` classifies the path (`SchemaRegistry.type_for`, or the type the caller already knows), locates root/body/ref (`TypeInfo.layout_of(path, verify=True)`), asks which row owns the ref (`Entity.get_by_asset_ref`) and settles the id through the indexer's `reconcile`; a path no type claims raises `NotAnAsset` (HTTP 404). `index_one(resolved, notify=, scope=, project_id=)` parses that one asset and syncs its row; `ensure_entity` returns the row, indexing on a miss, so the envelope `{type, id, root, body, editor, entity}` always names a row that exists. A miss NEVER triggers a full index run. `reindex_paths`, `reflect` and `flow show`/`resolve_display_target(discover=True)` go through the same two calls.

Both scan and index emit `progress_report` FlowData events via the shared indexer's `on_progress` callback. Scope is taken from the canonical wire format `?user=true&projects=A,B`; absent params resolve to an explicit "everything known" filter via `get_all_scope_filter()`. The legacy `?project_id=<id>` shim is ignored (logged as a warning).

### Search

**Source:** `flow_sdk/server/routes/search.py`

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/search?q=...&limit=...&record_type=...&status=...` | FTS5 full-text search; empty `q` browses all. Returns `indexer_ready` flag. |

> This module is **search-only**. The old `POST /api/v1/search/reindex[/{type}]` endpoints no longer exist — reindexing is `POST /fs-records/index`.

### Bootstrap `scan_info`

`GET /api/v1/graph/bootstrap` includes a `scan_info` field from `get_scan_info()` (`flow_sdk/system_tools.py`), which reads `index_log.get_index_status()` and sums `per_type.entity_count`:

```json
{
  "total_indexed": 0,
  "last_indexed_at": "2026-03-10T14:23:00+00:00",
  "never_indexed": false,
  "stale": true
}
```

### Scan resource actions

**Source:** `flow_sdk/builtin/faas/scan_actions.py` (`ScanActionsMixin`) + `scan_indexer.py`

`scan-resources`, `get-resource-summary`, `scan-item`, `scan-project`, and `list-projects` all route through `scan_indexer.*`, which drive the shared `FSIndexer` against scoped roots resolved by `_scan_scoped_roots()` (`get_all_scope_filter()` → `_resolve_scoped_roots`). Session-process actions (`scan-create-process`, `upsert-session-process`, `get-by-worker-id`, `find-session`) resolve sessions on disk via `_resolve_session_record` and create/heal `AgenticProcess` rows.

---

## Error Record Handling

### RecordError / ClaudeErrorRecord

**Source:** `flow_sdk/fs_store/operations/claude_error.py`, `flow_sdk/fs_store/operations/claude_debug_log.py`

Error records (`record_error`, `claude_error`) are registered via `flow_sdk/fs_store/indexer/registrations.py` (operations modules) but have **no FSIndexer walker** — they are runtime-only and excluded from `_BUILTIN_DEFAULT_TYPES` / orphan detection. `claude_error` records carry fingerprint-based dedup (SHA256 of normalized error text) and triage statuses (`open`, `ignored`, `ignored_until`, `task_created`), parsing `~/.claude/debug/*.txt`. Their cleanup is wired into `index_log.clear_index()`.

---

## Performance Summary

| Operation | Complexity | Notes |
|---|---|---|
| `FSIndexer.scan()` | O(V) | V = nodes visited across the DFS from the roots |
| `FSIndexer.index(types=T)` | O(V + R) | Type-gating skips unreachable walkers; R = refs parsed (skip-fresh avoids re-parse of unchanged) |
| `get_claude_session(uid, project=...)` | O(L) | One JSONL read, L = lines |
| `get_claude_session(uid)` (no project) | O(P) until match | P = project dirs scanned |
| `RecordQuery.apply()` | O(N log N) | Dominated by the sort |
| `index_log.get_index_status()` | O(T) | Reads per-type log timestamps; T = types |

---

## Known Issues

### Long index pass vs SQLite writer lock (mitigated)

Mitigated for the indexer: `index()` commits in batches of 50 (`_INDEX_COMMIT_BATCH`) and hands the lock to a queued writer before each record — see [database.md](database.md#begin-immediate--live), which also tracks the other back-to-back writers that do not hand over yet. The read-path `BEGIN IMMEDIATE` contention noted in `project_indexer_db_lock_contention.md` (issue #2) is deferred — concurrent reads still funnel through `BEGIN IMMEDIATE` and can contend during a heavy index.

### Destructive orphan action on a narrowed walk

A non-`INDEX` `orphan_action` combined with custom `roots` and no `scope_filter` would misclassify cross-scope-referenced records as orphans and wipe them. The code refuses this (falls back to `INDEX` + warning), but the safety relies on callers either widening the walk to global (`roots=None`), supplying a `scope_filter`, or naming the folders the cleanup is limited to (`orphan_roots` — a dependency indexed again after its checkout moved removes only what left that dependency's folder). A caller that bypasses the HTTP wrapper and constructs `IndexerOptions` directly must respect this contract.

### Self-heal indexing depends on an explicit path hint

`_try_self_heal_missing_entity` (graph route) only runs a single-file index when the caller passes `?hint_path=`. A 404 on an entity whose source exists on disk but was never indexed will not self-heal unless the caller supplies the path — consistent with the no-auto-walk rule, but a discoverability gap for callers unaware of the hint parameter.
