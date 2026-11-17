---
id: 91856acd-d005-470d-b3c8-0e762229408a
---

# Claude Guidelines for flow-cli


## Quick Start

### Prerequisites (Windows)

This repo uses git symlinks. On Windows, enable symlink support so they are checked out correctly:

```bash
# Enable symlinks globally (requires Developer Mode or elevated shell)
git config --global core.symlinks true
```

### Local Environment

Ports are configured in `.env.local` (repo root) and `ui/.env.local`:

| Variable            | File         | Purpose                                                                                                                                  |
| ------------------- | ------------ | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `LOCAL_SERVER_PORT` | `.env.local` | Backend server port                                                                                                                      |
| `VITE_PORT`         | `.env.local` | Frontend dev server port                                                                                                                 |
| `FLOW_INSTANCE`     | `.env.local` | Instance **name** the `flow` CLI targets (per-instance state under `~/.flow/instances/<name>/`). Default `prod`. This checkout is `oss`. |

> **The** **`flow`** **CLI is instance-scoped.** `FLOW_INSTANCE=<name> flow …` reads that instance's `~/.flow/instances/<name>/server.json` for the port; unset → `prod`. Agentic-process **workers inherit this automatically** — the backend pins `FLOW_INSTANCE` to its own instance when spawning a worker, so a worker's `flow record/navigate/context` calls always hit the backend that spawned it (not prod). A clear `Instance '<name>' is not running` error is raised when that instance has no `server.json`.

### Backend

```bash
# Install Python dependencies and start the backend server
uv run -m flow_sdk.server.run
```

The server runs at `http://localhost:$LOCAL_SERVER_PORT`. Bootstrap endpoint: `http://localhost:$LOCAL_SERVER_PORT/api/v1/graph/bootstrap`

### Frontend

```bash
# Install Node dependencies
cd ui && npm install

# Start the Vite dev server
npm run dev
```

The frontend runs at `http://localhost:$VITE_PORT` and calls the backend at `http://localhost:$LOCAL_SERVER_PORT` via the `__API_URL__` define in `vite.config.ts`.

> **Hub at** **`$FLOWPAD_HUB_URL`** **(default** **`localhost:8093`) is a separate service — run it from your hub checkout (it serves** **`/api/v1/login`) — NOT the minimal** **`flow-hub/`** **stub in this tree. Don't** **`pkill`/install into the wrong one.**

### Validating the HUB UI (non-negotiable)

**"Open the hub UI" means a frontend configured against the HUB server — never the local backend.** The hub page rendered against `localhost:$LOCAL_SERVER_PORT` is a *different runtime*: the local server declares `supported_pages: ["desk","hub"]`, so `isHubOnly()` is false, the full desktop API is present, and the type registry is populated. Every hub-only behavior — the API subset, `isHubOnly()` gates, missing `types` — is invisible there. Validating a hub change against the local backend proves nothing about the hub.

Use the checked-in hub-mode env, which is exactly this:

```bash
cd ui && npx vite --mode hubtest      # .env.hubtest.local → :4098, API http://localhost:8093
```

`.env.hubtest.local` sets `VITE_API_URL=http://localhost:8093`, `LOCAL_SERVER_PORT=8093`, `VITE_FORCE_HUB=true`, `FLOW_INSTANCE=hubtest`. Open `http://localhost:4098/dock/hub/home`. Confirm the wiring before trusting a screenshot: in the page, `window.__API_URL__` must be the hub, and `GET /api/v1/graph/bootstrap` must return `supported_pages: ["hub"]`. If it returns `["desk","hub"]` you are on the local server and looking at the wrong runtime.

Corollary: the hub's bootstrap ships `schemas` but **no `types`**, so the frontend SchemaRegistry is empty there and every `iconForType()` falls back to one generic glyph. Per-type icons cannot be validated on the hub until the hub publishes `types`.

### Spinning up an extra named instance (`scripts/instance_ctl.sh`)

To run a second, fully-isolated backend+frontend pair out of **this** checkout — e.g. to
stand in for the separate "bob"/app instance in conversation/collaboration testing, or to
verify a change in a real browser without touching your main dev server — use the launcher:

```bash
scripts/instance_ctl.sh launch <name> [--email E] [--password P] [--hub URL]
scripts/instance_ctl.sh status [<name>]
scripts/instance_ctl.sh list
scripts/instance_ctl.sh kill   <name> [--keep-env]
```

What `launch <name>` does (all isolated per instance):

* **Ports** follow the trailing digit of the name: `dev-1` → frontend `5001`, backend `6001`
  (band `500X` / `600X`; scans upward if busy). Backend avoids `6000` (ERR\_UNSAFE\_PORT),
  frontend avoids `5000` (macOS AirPlay).

* **Data dir** `~/.flow/instances/<name>/` — own DB, sodot, singleton lock, and launcher
  logs (`launcher-backend.log` / `launcher-frontend.log`).

* **Hub user** `<name>@local.test` (password `<name>-pw-1234` by default) is auto-signed-up
  on the hub (idempotent) and the instance is auto cloud-logged-in after the backend is healthy.

* Writes `.env.<name>.local` at the repo root; the frontend is started with
  `vite --mode <name>` so that file out-precedences `.env.local`. `FLOWPAD_SKIP_DOTENV=true`
  and `MINIHUB_RELOAD=False` are set so the injected env isn't clobbered and the backend
  stays single-process (PID/port kill is sufficient).

Both processes are spawned detached and survive the shell. Stop with `kill <name>` (removes
the registry + `.env.<name>.local` unless `--keep-env`). Example:

```bash
scripts/instance_ctl.sh launch dev-1            # → http://localhost:5001 (be 6001), user dev-1@local.test
scripts/instance_ctl.sh kill   dev-1
```

### Building for pip install

```bash
# Build UI assets into server/static/ (REQUIRED before packaging)
python build_ui.py

# Build the wheel
uv build
```

`build_ui.py` must run before `uv build` — it compiles the frontend into `server/static/assets/` which gets included in the wheel via `package-data` in `pyproject.toml`. Without this step, the pip-installed server will serve the HTML shell but 404 on JS/CSS assets. The deploy script (`scripts/deploy_to_github.sh`) runs `build_ui.py` automatically.

## URL-first navigation (non-negotiable)

The only allowed flow for any tab / view / asset / entity click in the UI is:

```
click → navigate(url) → react-router runs the loader → loader writes context
       → context-derived hooks update → UI renders
```

That means, on every click handler that changes "what is shown":

1. **The click handler only calls** **`navigation.openDock(...)`** **(or another** **`navigation.*`** **shortcut).** Nothing else.
2. **No optimistic writes to** **`dataContext`, viewer stores, or any global state from the click handler.** Not "for instant feel", not "to avoid the loader's async work", not "the loader will overwrite it with the same value anyway". Those rationales are how the inversion keeps creeping back. The loader is the single writer.
3. **The component's** **`active`** **/** **`selected`** **state must be derived from** **`currentDock`** **(URL)**, not from `dataContext.activeX` set by an upstream click. If `useDockNavigation().currentDock` says "this is the active pointer", that is the active pointer.
4. **Loaders must be fast.** If a loader awaits a WS-bound or PTY-bound side effect, move that side effect into a `useEffect` on the mounted view. The loader resolves entity identity; the view does its own attach/connect on mount. Don't compensate for a slow loader with optimistic-write hacks elsewhere — fix the loader.

If you find yourself writing `dataContext.set*(...)` immediately before `navigation.openDock(...)` in a click path, stop. That is the broken pattern. Delete the writes and make the active-key derivation URL-first.

## Test timeouts (non-negotiable)

**NEVER raise a test timeout to make a test pass. EVER. No exceptions without explicit user approval, every time.**

Applies to every form: `@pytest.mark.timeout(N)`, `--timeout=N`, `stream_transcript(timeout=…)`, Playwright `expect.timeout` / `actionTimeout` / `testTimeout`, any `waitFor(timeout=…)`, any in-test polling budget.

If a test fails on time, the production code is too slow or stalls — that's the bug. Fix the slow path; keep the cap. Moving a test into `tests/long_tests/` does NOT grant license to bump its in-file timeout — the cap stays unless the user says otherwise. If you genuinely believe an exception is warranted, STOP and ask before editing. Don't add `@pytest.mark.flaky` / `reruns` as a workaround either.

**This is not limited to tests, and "it's not technically a test timeout" is not an out.** The rule is about the INTENT: never raise — or newly add — ANY wait/timeout/retry/backoff/poll budget anywhere (test OR production/runtime code) in order to make an error, flake, hang, or contention symptom go away. This explicitly includes, without limitation: SQLite/DB `busy_timeout`, SQLAlchemy/driver `connect_args={"timeout": …}` or `pool_timeout`, HTTP/client `timeout=…`, `asyncio.wait_for(…)`, lock-acquire timeouts, retry counts / `max_attempts`, `sleep`/backoff durations, and debounce/throttle intervals. A symptom like `database is locked`, a 5xx, a race, or "it's slow" means there is real contention or a real slow/stalling path — **fix that root cause** (remove the contention, isolate the writer, make the call fast, fix the stall). Widening a wait to ride past the symptom is the same banned move as bumping a test timeout. If you think a longer wait is genuinely the correct fix (not a mask), STOP and get explicit user approval first, every time — do not decide unilaterally on "spirit."

## Entity id policy (non-negotiable)

**UUID v4 is the entity id. The one exception is a READ-ONLY asset, whose id may be v5 derived from its file path.** An id is a name, not a fact about the thing — it does not encode which account a source serves or which record a row mirrors. Anything that needs *that* is a **lookup on the natural key**, not id arithmetic.

Why the exception and nothing else: a read-only asset has no row of its own to look up — the file IS the record, so its id has to fall out of the path or a rescan would mint a new entity for the same file. Everything else has a row, and a row can be queried.

**Never invent a new deterministic id.** If you catch yourself writing `uuid5(...)` to make a re-run "converge on the same row", stop: query for the row instead. `SourceItem.find_existing` (`flow_sdk/builtin/source_item.py`) and `DataSource.find_for_account` are the shape — the lookup gives the same idempotency, works on rows minted before the key existed, and does not silently break when a key component changes.

* **Mint through one place.** Construct ids only via `mint_uuid(key=None, *, namespace=...)` in `flow_sdk/api/api_types/identifier.py`: `uuid5(namespace, key)` when a stable key is given, else `uuid4`. Don't hand-roll `uuid.uuid4()` / `uuid5(...)` at call sites — route through the minter (or `Entity.allocate_id` for a row-only entity, or `TypeInfo.mint_entity_id` for a filesystem asset — both use it). New code passes no key.

* **Validate on adopt.** Any id taken from outside the minter — a markdown/asset **frontmatter** **`id:`**, a slug, a client-supplied id — must pass `is_valid_entity_id` (UUID v4/v5) before it's adopted. If it doesn't (e.g. a hand-authored v7), **ignore it and derive a stable v5 instead** — never let a foreign id become an entity id. `TypeInfo.mint_entity_id` is the filesystem adoption gate around the pure per-type carrier readers; `Entity.allocate_id` enforces the row-only entity-side gate. New id-adopting paths must use one of those seams.

* **Two predicates, don't confuse them.** `is_valid_uuid` / `UUID_PATTERN` are deliberately **version-agnostic** (URL/VFS path matchers and `@local` parsing depend on that) — do NOT tighten them. `is_valid_entity_id` is the **mint/adopt policy gate** — use it wherever an id is born or adopted. It keeps accepting **v4 and v5**: read-only assets are v5 by design, and so are rows minted before this rule. Tightening it to v4-only would orphan both.

* **Validators must agree at v4/v5.** The frontend `ts_sdk/src/models/TypeId.ts` regex (`…-[45]xxx-…`) and the hub `flowpad/hub/api/identifier.py` must accept exactly v4/v5. A mismatch (e.g. a stricter frontend) means a backend-minted id can poison entity resolution — see the v7 incident where one fixture's v7 frontmatter id broke `useEntityByPath`'s whole bulk list.


## Backend URLs in the frontend (non-negotiable)

**Application code never touches a backend URL.** No `__API_URL__`, no `config.SERVER_URL`, no hand-built `http://localhost:…` strings in components, hooks, or prompts. The ONLY consumer of the API base URL is the SDK config bootstrap (`ts_sdk/src/config/load_config.ts`). Everything above it goes through the two sanctioned channels:

1. **`dataManager`** (entities, queries, actions via `ActionInfo`) — the default for anything entity-shaped.
2. **`apiClient`** (`import apiClient from '@sdk/client'`) — the worst-case escape hatch for non-entity REST routes; it carries the base URL, auth, and the `{status,data}` envelope unwrapping. Pass it a **path** (`/api/v1/...`), never a full URL.

If a backend route can't be called through `apiClient` because it doesn't return the standard `ApiResponse` envelope, fix the route to return the envelope — don't fall back to `fetch`. Workers/skills resolve their own backend via the pinned `FLOW_INSTANCE` (`~/.flow/instances/<name>/server.json`), never via a URL baked into a prompt or file.

## Type icons (non-negotiable)

**Every per-type icon in the UI comes from the backend type registry (`TypeInfo.icon`) — never hardcode a glyph for an entity type at a call site.** Resolve it at render time via `iconForType(type)` (`ui/src/components/graph-view/icons/iconRegistry.ts`), which reads the bootstrap-loaded SchemaRegistry and falls back to a generic document glyph for unknown/icon-less types. If a type's icon is wrong or missing, fix its `TypeInfo` (`flow_sdk/schema/type_info/<type>_*info.py`; types that declare only a name, icon and visibility share `plain_type_info.py`) so every surface picks it up — don't patch the one component.

## FlowCall — recognize the call-and-result contract

**FlowCall** names Flowpad's mechanism for invoking work, receiving a structured
outcome and value, and composing results. `ReturnedValue` is its answer contract;
`ComputeOp`, `Wizard`, and `ProcessCall` are participating parts, not synonyms.
For questions about FlowCall, ReturnedValue, or how work calls return and compose
values, start with [the FlowCall contract](docs/snippets/call-returns.md) and
`flow_sdk/schema/data_spec/returned_value_spec.py`. Follow the actual symbols
before investigating `ActionInfo` or `ApiResponse` transport plumbing.
Keep the architectural name distinct from existing code identifiers.

A **FlowCall block** is an existing `ComputeOp` with declared `input` and `output` shapes. Python blocks use `compute_op.json` plus `call.py:call` and return `ReturnedValue`; other variants keep their existing entry points. Lists are whole values by default; per-item calls are explicit. Chain validated values through Wizard-backed composition. Required output needs `exit_code == OK` and value presence: a skip, admission, or ambiguous legacy null is not completed data. Read [the contract](docs/snippets/call-returns.md) before adding a local loader or result protocol.

Durable work uses `ComputeOp.start` and `get_call` with exact block/call IDs.
Admission has no completed output; interrupted work is not replayed automatically.
Check installed capabilities before migrating callers, and use `CallContext.attach_executor`
to record a child executor rather than searching by process name or start time.

## Naming — check the glossary before inventing a noun

**[`docs/glossary.md`](docs/glossary.md) is the cross-walk between our vocabulary, Claude Code's, and OpenClaw's.** Read it before naming a new entity, and keep two rules:

* **Say whether it mirrors a provider or is ours.** `DynamicWorkflow`/`WorkflowRun` mirror Claude Code's Workflow tool; `GraphWorkflow`/`GraphWorkflowRun` are ours. A provider mirror follows the provider's format and lives under its dot-dir; a native asset is `AssetClass.REPO` under `agentic-assets/<family>/`.
* **Don't reuse an already-taken word.** `Flow` means a chat message (`FlowMessage`) and a bus envelope (`FlowEvent`); `Graph` means the entity graph, `GRAPH_CONTEXT`, and `graph-view`; `Workflow` means the two Claude Code mirrors. That's why ours is the compound `GraphWorkflow` — bare `Graph*` and bare `Workflow*` are both ambiguous.

* **`Agent` is reserved; the `.claude/agents/*.md` prompt asset is `SubAgent`** (type value `subagent`) — Claude Code's own word for it. The bare noun is held for the hub-level launchable principal. Note the deliberate split: the **entity** is `subagent`, the **directory and family** stay `agents` because Claude Code owns that path, and `AGENTS_SPEC_FIELDS` mirrors its `--agents` JSON verbatim. Also don't confuse the graph **node kind** `node_type: "agent"` (a spawned worker station, which *references* a SubAgent) with the entity type.

### Staging OAuth validation

- Use the existing Chrome extension connection (`debugMcp` browser tools) for browser validation. Do not ask the user to enable Chrome remote debugging or switch to the real-browser CLI when the extension is available.
- The installed ChatGPT extension is reachable through the bundled browser client in `mcp__node_repl__js`: import `browser-client.mjs`, assign the result of `setupBrowserRuntime()` to `agent`, and select the extension browser with profile `langware.ai`. `debugMcp` may instead be configured for CDP; inspect its configuration before calling it an extension connection. If browser actions report a missing Codex executable, check `CODEX_CLI_PATH` against the installed app's `codex-cli/bin/codex` path.

- The real hub repository is the private `flowpad-hub` checkout next to this one; inspect its `flowpad/hub/app/actions/oauth/` implementation for OAuth work.
- Validate OAuth against `https://staging.flowpad.ai`, using Chrome profile `langware.ai` signed in with a `@langware.ai` staff account.
- Validate both the deployed cloud UI and the OSS local app against staging, including connected-state updates without a browser refresh. A local hub or local frontend alone does not prove staging deployment or local-backend synchronization.
- User-facing UI belongs in `flowpad-oss`, never the hub repo’s legacy `flowpad/ui`. Read the hub repository guidance before changing hub code.
