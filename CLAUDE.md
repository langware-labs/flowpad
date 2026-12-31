---
id: 91856acd-d005-470d-b3c8-0e762229408a
version: 3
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

> **Smart navigation on a local hub needs `JEV_API_KEY` in the hub's env.** A local hub keys its built-in decision endpoint from it at startup; without it the hub logs a warning and every request goes to the assistant, even "open preferences".

### Validating the HUB UI (non-negotiable)

**"Open the hub UI" means a frontend configured against the HUB server — never the local backend.** The hub page rendered against `localhost:$LOCAL_SERVER_PORT` is a *different runtime*: the local server declares `supported_pages: ["desk","hub"]`, so `isHubOnly()` is false, the full desktop API is present, and the type registry is populated. Every hub-only behavior — the API subset, `isHubOnly()` gates, missing `types` — is invisible there. Validating a hub change against the local backend proves nothing about the hub.

Use the hub-mode env. It **cannot** be checked in — `.gitignore` ignores both `.*.local` and `*.env*`, so no committed copy or `.example` is possible — write it once per checkout:

```bash
cat > .env.hubtest.local <<'EOF'
FLOW_INSTANCE=hubtest
LOCAL_SERVER_PORT=8093
VITE_API_URL=http://localhost:8093
VITE_PORT=4098
VITE_FORCE_HUB=true
FLOWPAD_HUB_URL=http://localhost:8093
FLOWPAD_SKIP_DOTENV=true
EOF
cd ui && npx vite --mode hubtest      # → :4098, API http://localhost:8093
```

Open `http://localhost:4098/dock/hub/home`. Confirm the wiring before trusting a screenshot: in the page, `window.__API_URL__` must be the hub, and `GET /api/v1/graph/bootstrap` must return `supported_pages: ["hub"]`. If it returns `["desk","hub"]` you are on the local server and looking at the wrong runtime.

The hub's bootstrap now ships `types` alongside `schemas`, so the frontend SchemaRegistry IS populated there and `iconForType()` resolves per-type icons. (It did not until the hub started publishing `types`; a stale note here used to say otherwise.)

### Spinning up an extra named instance (`scripts/instance_ctl.sh`)

To run a second, fully-isolated backend+frontend pair out of **this** checkout — e.g. to
stand in for the separate "bob"/app instance in conversation/collaboration testing, or to
verify a change in a real browser without touching your main dev server — use the launcher:

```bash
scripts/instance_ctl.sh launch <name> [--email E] [--password P] [--hub URL] [--keep] [--prod-ui]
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

An instance launched **from a Flowpad session ends itself** once that session is over and nobody has
used it for 8 awake hours (no request or open page, and nothing running in a terminal: an agent at rest does not count). `launch <name>` brings it back
with its data, which a later `launch` of any instance deletes after 7 days. Pass `--keep` for an
instance you hand over to someone: it runs until `kill`, like one a person launches.

`--prod-ui` serves a **production build** of the UI on the same frontend port instead of the Vite dev server. Use it
for browser suites that time out on the dev server, where one page load fetches about 2,000 modules. `launch` builds
into `~/.flow/instances/<name>/ui-build` before it starts anything (minutes; log in `launcher-ui-build.log`), and
builds again only when the UI's source or environment changed. A plain `launch <name>` keeps this UI until `kill`.
Its limits: a UI edit shows only after the next `launch`, and dev-only code (`import.meta.env.DEV`) is not in it.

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

The full algorithm — seven steps, seven invariants (one entry, one redirect decided before any write, no runtime work in loaders, a warm visit asks the backend for nothing, one layout rule, a runtime lives as long as its tab, a redirect takes the place of only the URL being loaded) and the test enforcing each — is **[`docs/navigation/dock-loading.md`](docs/navigation/dock-loading.md)**. A new view type needs a row in `ui/tests/unit/dock-loader/dock-loader-matrix.test.ts`; the coverage guard fails without one.

## Test timeouts (non-negotiable)

**NEVER raise a test timeout to make a test pass. EVER. No exceptions without explicit user approval, every time.**

Applies to every form: `@pytest.mark.timeout(N)`, `--timeout=N`, `stream_transcript(timeout=…)`, Playwright `expect.timeout` / `actionTimeout` / `testTimeout`, any `waitFor(timeout=…)`, any in-test polling budget.

If a test fails on time, the production code is too slow or stalls — that's the bug. Fix the slow path; keep the cap. Moving a test into `tests/long_tests/` does NOT grant license to bump its in-file timeout — the cap stays unless the user says otherwise. If you genuinely believe an exception is warranted, STOP and ask before editing. Don't add `@pytest.mark.flaky` / `reruns` as a workaround either.

**This is not limited to tests, and "it's not technically a test timeout" is not an out.** The rule is about the INTENT: never raise — or newly add — ANY wait/timeout/retry/backoff/poll budget anywhere (test OR production/runtime code) in order to make an error, flake, hang, or contention symptom go away. This explicitly includes, without limitation: SQLite/DB `busy_timeout`, SQLAlchemy/driver `connect_args={"timeout": …}` or `pool_timeout`, HTTP/client `timeout=…`, `asyncio.wait_for(…)`, lock-acquire timeouts, retry counts / `max_attempts`, `sleep`/backoff durations, and debounce/throttle intervals. A symptom like `database is locked`, a 5xx, a race, or "it's slow" means there is real contention or a real slow/stalling path — **fix that root cause** (remove the contention, isolate the writer, make the call fast, fix the stall). Widening a wait to ride past the symptom is the same banned move as bumping a test timeout. If you think a longer wait is genuinely the correct fix (not a mask), STOP and get explicit user approval first, every time — do not decide unilaterally on "spirit."

## The `long` tier — 1s is the unit ceiling

**A unit test that takes more than 1 second is not a unit test.** The fast tier exists to answer "did I break something" in a couple of minutes; a handful of wall-clock-bound tests otherwise dominate it (before this rule, 55 of 6764 tests held half the runtime).

Two forms, one tier:

* **A whole file that is wall-clock-bound lives in** **`tests/long_tests/`.** That is the default when every test in the module is slow.

* **A single slow test that shares fixtures with fast siblings gets** **`@pytest.mark.long`** and stays where it is. Splitting one test out of a module just to fork its fixtures buys nothing.

The two forms are selected differently, and `-m long` does NOT find the files — the directory is their only signal:

```bash
pytest tests/unit                 # fast tier only (long-marked tests deselected)
pytest tests/unit --long          # fast tier + its marked outliers
pytest tests/unit -m long         # ONLY the marked outliers, not tests/long_tests/
pytest tests/long_tests           # the slow FILES (no marker involved)
```

Marked tests are **deselected**, not skipped — a skip still reports as a test and buries the fast tier's signal. The deselection is repo-wide and applies to the DEFAULT run only: **CI and** **`scripts/deploy_to_github.sh`** **both pass** **`--long`**, so the marker never takes a test out of the gate, only out of the inner loop. If you mark a test, you have changed how long CI takes, not what CI covers — anything that genuinely should not run in CI belongs in the excluded-tier list in `.github/workflows/test.yml`.

Annotate the marker with the measured cost — `@pytest.mark.long  # 6.01s` — so the next reader can tell a test that legitimately does 6s of work from one that is quietly waiting.

**The marker classifies; it does not excuse.** It is not a licence to raise a timeout, and it is not where a test goes to hide a slow production path. Before marking, ask why the test is slow: if the answer is "it waits for a fixed budget" or "it spawns a real PTY", classify it. If the answer is "the code under test stalls", that is a bug — fix it. A `RUN_SCRIPT` timeout test sat at 10.2s because the handler killed only the script and not its process group, so a 1s timeout bounded nothing; the fix took it to 0.31s and it never needed the marker.

## Verification rigs are discarded by default

A **rig** — a harness built to prove one change (an A/B screenshot comparison, a
seeded-instance runner, a one-off scenario suite, a repro script) — **does not get
committed**. Build it in the session scratchpad, or untracked in the worktree, use
it, and report what it proved; keep the evidence (reports, screenshots) outside the
repo. Only the change and its durable tests (unit / matrix / the browser tiers that
already exist) land on the branch.

Commit a rig only when the user explicitly asks to keep it. If a rig turns out to be
generally useful, say so and ask — don't decide by committing it.

**Why:** a rig is sized to one change and rots the moment the code moves (the
host-tabs A/B rig was 1,454 lines against \~157 lines of product code).

## We don't take a dump on the source code (non-negotiable)

Every line that lands in the tree is a line someone maintains forever. Before you
commit, once everything passes, **clean up after yourself**:

* **Tests stay proportional to the change.** Keep the few durable tests that pin the
  behavior; cut duplicates, near-identical cases and scaffolding. Thousands of test
  lines for a ~1k-line feature is a dump, not coverage.
* **No rigs, fakes, stress suites or temp files** in the tree (`*_tmp*`, `zz_*`,
  repro scripts, one-off harnesses). They live in your scratchpad.
* **Report your footprint.** Say how many lines you added, split into product and
  tests, and what you removed.

**Why:** on 2026-11-03 one feature left ~6,800 uncommitted lines on agent-sharing-5,
of which ~970 were product code and ~3,500 were tests and one-off rigs.

## Entity id policy (non-negotiable)

**UUID v4 is the entity id. The one exception is a READ-ONLY asset, whose id may be v5 derived from its file path.** An id is a name, not a fact about the thing — it does not encode which account a source serves or which record a row mirrors. Anything that needs *that* is a **lookup on the natural key**, not id arithmetic.

Why the exception and nothing else: a read-only asset has no row of its own to look up — the file IS the record, so its id has to fall out of the path or a rescan would mint a new entity for the same file. Everything else has a row, and a row can be queried.

**Never invent a new deterministic id.** If you catch yourself writing `uuid5(...)` to make a re-run "converge on the same row", stop: query for the row instead. `SourceItem.find_existing` (`flow_sdk/builtin/source_item.py`) and `DataSource.find_for_account` are the shape — the lookup gives the same idempotency, works on rows minted before the key existed, and does not silently break when a key component changes.

* **Mint through one place.** Construct ids only via `mint_uuid(key=None, *, namespace=...)` in `flow_sdk/api/api_types/identifier.py`: `uuid5(namespace, key)` when a stable key is given, else `uuid4`. Don't hand-roll `uuid.uuid4()` / `uuid5(...)` at call sites — route through the minter (or `Entity.allocate_id` for a row-only entity, or `TypeInfo.mint` for a filesystem asset — both use it). New code passes no key.

* **Validate on adopt.** Any id taken from outside the minter — a markdown/asset **frontmatter** **`id:`**, a slug, a client-supplied id — must pass `is_valid_entity_id` (UUID v4/v5) before it's adopted. If it doesn't (e.g. a hand-authored v7), it never becomes an entity id: `TypeInfo.mint` (`fs_store/schema_registry.py`) raises `ForeignId` on a foreign carrier id (`read_id` / `read_identity` are the pure reads, never write); `Entity.allocate_id` re-hashes it into `uuid5(DNS, "<type>:<id>")`. Those two are the adoption gates — filesystem and row-only. New id-adopting paths must use one of those seams.

* **Two predicates, don't confuse them.** `is_valid_uuid` / `UUID_PATTERN` are deliberately **version-agnostic** (URL/VFS path matchers and `@local` parsing depend on that) — do NOT tighten them. `is_valid_entity_id` is the **mint/adopt policy gate** — use it wherever an id is born or adopted. It keeps accepting **v4 and v5**: read-only assets are v5 by design, and so are rows minted before this rule. Tightening it to v4-only would orphan both.

* **Validators must agree at v4/v5.** The frontend `ts_sdk/src/models/TypeId.ts` regex (`…-[45]xxx-…`) and the hub `flowpad/hub/api/identifier.py` must accept exactly v4/v5. A mismatch (e.g. a stricter frontend) means a backend-minted id can poison entity resolution — see the v7 incident where one fixture's v7 frontmatter id broke `useEntityByPath`'s whole bulk list.

## Backend URLs in the frontend (non-negotiable)

**Application code never touches a backend URL.** No `__API_URL__`, no `config.SERVER_URL`, no hand-built `http://localhost:…` strings in components, hooks, or prompts. The ONLY consumer of the API base URL is the SDK config bootstrap (`ts_sdk/src/config/load_config.ts`). Everything above it goes through the two sanctioned channels:

1. **`dataManager`** (entities, queries, actions via `ActionInfo`) — the default for anything entity-shaped.
2. **`apiClient`** (`import apiClient from '@sdk/client'`) — the worst-case escape hatch for non-entity REST routes; it carries the base URL, auth, and the `{status,data}` envelope unwrapping. Pass it a **path** (`/api/v1/...`), never a full URL.

If a backend route can't be called through `apiClient` because it doesn't return the standard `ApiResponse` envelope, fix the route to return the envelope — don't fall back to `fetch`. Workers/skills resolve their own backend via the pinned `FLOW_INSTANCE` (`~/.flow/instances/<name>/server.json`), never via a URL baked into a prompt or file.

## One view on the hub and the desktop (non-negotiable)

**Every view is shared between the hub and the desktop unless the user approved otherwise for that view.**
A view (a help desk, an agent, a project page) is one component that both runtimes render; a feature that
needs a page gets it once, not a hub page and a desktop page. What differs between the two is gated inside
the shared view (`isHubOnly()`, the API subset), never forked into a second view. A view that exists on one
side only is a gap to fill, not a design. An approved exception is noted in the view's own source with its
date and reason.

## Type icons (non-negotiable)

**Every per-type icon in the UI comes from the backend type registry (`TypeInfo.icon`) — never hardcode a glyph for an entity type at a call site.** Resolve it at render time via `iconForType(type)` (`ui/src/components/graph-view/icons/iconRegistry.ts`), which reads the bootstrap-loaded SchemaRegistry and falls back to a generic document glyph for unknown/icon-less types. If a type's icon is wrong or missing, fix its `TypeInfo` (`flow_sdk/schema/type_info/<type>_*info.py`) so every surface picks it up — don't patch the one component.

## Data shapes — every schema is a `DataSpec` subclass, every value its instance (non-negotiable)

Three words, never mixed up (`docs/glossary.md`):

* **kind** — a NAME, a dot-path tag (`navigator.decision`, `ingest.source_item`): what a schema is registered and looked up by.

* **schema** — the DEFINITION registered under a kind: a `DataSpec` subclass in Python, or a `agentic-assets/data_schema/<kind>/` folder (`data_schema.json` + `description.md`) that compiles into one. Same registry, same viewers either way.

* **value** — an INSTANCE of a schema: the object in memory, or its JSON / folder on disk.

Say "the `diagnosis` schema" and "a diagnosis value" — never "a DataSpec" on its own.

**A shape that travels — a launch payload, an ingestion envelope, a file header, an agent's** **`input`/`output`** **— is a value of a** **`DataSpec`** **schema (`flow_sdk/schema/data_spec/spec.py`). Never a bare** **`BaseModel`, a dataclass, a** **`TypedDict`, or a hand-rolled dict.** One type system, not two: validation, JSON Schema and error reporting are Pydantic's own, and the schema is nameable in the same tag ontology as everything else.

Three tiers, one base:

* **plain** **`DataSpec`** — a value that travels between tiers (`SourceItemSpec`, `FileRef`, `FolderSpec`). The base is already `frozen=True` and `extra="forbid"`; a value is a value.

* **`AssetDocumentSpec(DataSpec)`** — the schema IS an asset's document (`AgentSpec` → `agent.json`, `DataSourceSpec`, `ComputeOpSpec`, `DataSchemaDocSpec`), and the class IS the field list: what it declares is what is read and written. **`extra="ignore"`** here, not forbid — a hand-edited file with a stray key still loads.

* **`FrontMatter(AssetDocumentSpec)`** / **`SectionedHeader`** — the schema is a markdown file's header (`SubAgentSpec`) or a sectioned JSON report (`AgentTraceSpec`, `UsageReportSpec`). Also `extra="ignore"`.

* **`extra="forbid"`** **on a plain** **`DataSpec`** **is the point.** A caller who misspells a key gets an error, not a row with an empty field. So a constructor that reads a FOREIGN dict (a vendor config entry, a provider payload) must **project field by field — never** **`**body`**. That makes the hop deliberately lossy: a vendor key we don't model is dropped, and that is the contract, not a bug.

* **Register a** **`spec_kind`** **when the schema should be nameable** (`"ingest.source_item"`, `"folder"`) — its kind, resolved through the ONE `SchemaRegistry`. Reserved primitives are `string` / `int` / `float` / `bool` / `date` (`PRIMITIVES` in `_kinds.py`) plus `binary` (`io/native.py`); anything else is a registered kind or anonymous.

* **Registration is import-time, and forgetting it fails SILENTLY.** `__pydantic_init_subclass__` only fires once the module is imported; an unreachable kind resolves to `Any` — *"legal, opaque, never minted"* — so you get an untyped field and no error anywhere. Make it reachable from `register_builtin_kinds()` (`data_spec/_kinds.py`), the way `dataset_spec` is.

* **The authoring form** (how a schema is written as data — `data_schema.json`, an agent's `input`/`output`) is `"string"`, `{field: shape}`, `[shape]`, plus `?shape` (optional) and `"?[shape]"` (an optional list), `enum:a|b` (closed set), `{"*": shape}` (map), and a kind name as a field (`"crm.company"` — a value or a `<kind>.id.<uuid>` reference; `"a|b"` for several kinds, reference only). Those extras are INPUT only: `to_authoring_form` renders a hand-written class back without them, and a `dict[...]` field renders ONLY on a class carrying a `spec_kind` (it short-circuits to the kind). `FolderSpec.files` is the precedent; the same field on an unregistered class raises `no authoring form for ...`.

## Nothing from a project runs without the user's approval (non-negotiable)

**An automation's on/off belongs to the machine it runs on and is never read from or written to git.** A
project can only *recommend* an automation (`recommended` in its `trigger.json`); one that arrives with a
project stays off until the user turns it on here — the project's setup window offers it (Enable / Disable),
and a `git pull` that changes it never moves the choice. The one writer is `set_trigger_on`
(`flow_sdk/builtin/trigger.py`); the rules are in [`docs/automations.md`](docs/automations.md) "On, off and
recommended". A machine the hub runs only for a deployed agent is the exception: the deploy was its owner's
approval, so recommended rules are on there.

## Data sources are self-contained assets (non-negotiable)

**A data driver is an asset, and EVERYTHING one driver needs lives in its asset folder** — `agentic-assets/data_driver/<name>/`: `data_driver.json` (the `DataDriverSpec`), `source.py` (the one `flow_sdk.sources.Source` subclass, with the source's own `query()` and classmethods for send addressing, cache roots, webhooks, permalinks), any helper modules it splits into (`transport.py`, a mapper), its `tests/`, its editor webapp, and a `README.md` when the driver needs explaining. The manifest `name` is the folder name and the registry key. Shipped and authored sources are the same kind of thing and load through the same loader.

* **A configured data source is its own asset** — `agentic-assets/data_source/<name>/data_source.json` (the `DataSourceSpec`: file keys `data_driver_name` / `data_driver_config` are aliases of the fields `provider` / `config`; owner, `poll_interval_seconds`, `window_days` — never a secret). The standard for every asset: the `XSpec` schema is the file, the FSRecord holds internal metadata, the `X(Entity)` row is the index to query. `DataDriver` (`flow_sdk/builtin/data_driver.py`) is the row AND the loaded driver: `await DataDriver.get(name)`, then `driver.create_config(**fields)` (the typed, validated `Config`) and `driver.create_source(config, name=...)` build a `DataSource` in memory, and `save()` writes it.

* **Outside an asset folder only GENERIC machinery may exist** — the contract (`flow_sdk/sources/`: values, protocols, errors, base classes, conformance kit, test doubles), the loader/registry, the sync engine, reflection, projection, generic routes and generic UI. **No provider name used as a key, no provider module import, no provider-specific branch or table** anywhere in `flow_sdk/`, `ts_sdk/src`, `ui/src`. If machinery needs a fact about a source, the source declares it (a manifest field or a classmethod) and the machinery asks. The gate also fails on provider-named modules, `PROVIDER`/`SOURCE`/`DRIVER` constants naming a driver, and `<Driver>MessageSpec` classes outside asset folders.

* **Asset code may import the public SDK** (`flow_sdk.sources`, `flow_sdk.connections`, `token_for`, the hub client, `instance_settings`). It never imports another asset.

* **A person's message channel is saved for Me, never for the project.** The add form asks **Me / Project**: a message channel starts on Me (the user scope, in no project and not in git), any other data source on Project; off the form, only a NAMED project places a channel (`DataSource._resolve_scope_project`, `docs/data-management/data-source-asset.md`). Whatever is in a project folder is a setup requirement of that project and of every project packaging it.

* **Never commit a personal or company identifier in a data source** — an account or mailbox name, a person's or company's name (`LinkedIn (langware)`), a user id, a workspace or channel id — in `data_source.json`, its folder name, or anywhere else in the asset, unless the user explicitly approved that commit. `tests/unit/test_project_assets_are_project_business.py` fails on a person's channel, or a required credential, that this repo would carry.

* **Exceptions need the user's explicit approval, every time.** An approved exception is recorded with its date and reason in `EXCEPTIONS` in `tests/unit/test_data_sources_are_self_contained.py` — that test is the gate, and it fails on any trace not listed. Don't add an entry yourself; ask.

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

**[`docs/glossary.md`](docs/glossary.md)** **is the cross-walk between our vocabulary, Claude Code's, and OpenClaw's.** Read it before naming a new entity, and keep two rules:

* **Say whether it mirrors a provider or is ours.** `DynamicWorkflow`/`WorkflowRun` mirror Claude Code's Workflow tool; `GraphWorkflow`/`GraphWorkflowRun` are ours. A provider mirror follows the provider's format and lives under its dot-dir; a native asset is `AssetClass.REPO` under `agentic-assets/<family>/`.

* **Don't reuse an already-taken word.** `Flow` means a chat message (`FlowMessage`) and a bus envelope (`FlowEvent`); `Graph` means the entity graph, `GRAPH_CONTEXT`, and `graph-view`; `Workflow` means the two Claude Code mirrors. That's why ours is the compound `GraphWorkflow` — bare `Graph*` and bare `Workflow*` are both ambiguous.

* **`Agent`** **is reserved; the** **`.claude/agents/*.md`** **prompt asset is** **`SubAgent`** (type value `subagent`) — Claude Code's own word for it. The bare noun is held for the hub-level launchable principal. Note the deliberate split: the **entity** is `subagent`, the **directory and family** stay `agents` because Claude Code owns that path, and `AGENTS_SPEC_FIELDS` mirrors its `--agents` JSON verbatim. Also don't confuse the graph **node kind** `node_type: "agent"` (a spawned worker station, which *references* a SubAgent) with the entity type.


## Notifications = message arrival only (non-negotiable)

**A toast/notification is shown for one thing: a message arriving in a conversation.** Results, status and next
steps (a diagnosis finished, a fix is ready, "report it") are messages in the conversation, never a custom
notification with its own buttons. The message's arrival raises the standard new-message notification — that's it.
Its buttons and view come from that conversation's app (`show({notification})`, `docs/snippets/conversation-apps.md`);
Flowpad draws the buttons, and nothing else may put one there.

**The one approved exception (2026-12-29, the owner): a meeting reminder.** A calendar event pops up from 15 minutes
before it starts and again 1 minute before (`ui/src/components/calendar-view/MeetingReminders.tsx`). Automations
never remind, and nothing else may use this as a precedent.

**App status is not a notification.** A ready desktop update shows as the top bar's "Update ready" indicator and
a green dot on the footer's version chip (`ui/src/components/update-ready/`); both open the version popover,
where the update is applied.

**Email rules are the hub's, never per-machine preferences.** Every system email has a kind (a dot path, hub
`app/services/email_kinds.py`); muting is the hub `notification_rule` entity `{rule_key, muted}`, shown by ONE view,
`NotificationsView` at `/dock/hub/notifications[/<rule key>]` (the mute link's target, on the hub and the
desktop alike). Don't store email choices in `preferences.json`, and don't add a desk-only copy of the view.
