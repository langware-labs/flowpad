---
id: db782822-f4f5-4535-aec4-8027ac9d11c0
---
# Data source management: layers and phases

> The layers connections, Credentials and data sources are built in, then the plan (December 2026) for building
> what [connections.md](../connections.md) states. The layers stay; the plan goes out of date as phases ship.

## The rule

1. Code in a layer imports only its own layer or lower ones.
2. A phase ships on its own: tests green, nothing half-connected, and it says what the user gains.
3. One question has one function. Callers ask it; none works the answer out again.

## The layers

| Layer | Answers | Main code | May not know about |
|---|---|---|---|
| 1 Shapes | What does a need, a connection, a Credential look like? | `schema/data_spec/`, `sources/` values, errors and protocols, `dependencies/declared.py` | storage, network, rows |
| 2 Connection | Is this account connected, and does it cover these scopes? | `core/oauth/`, `core/connections/`, hub plugins | Credentials, sources |
| 3 Credential and load | Which values exist, what is missing, give me them | `builtin/credential.py`, `builtin/credential_*.py` (including `credential_status.py`, except the audit below), `secrets/` | sources, setup |
| 4 Data source | Create, sign in, verify, sync, send | source classes (`sources/`, the drivers), `data_source.py`, `data_driver.py`, `source_requirements.py` (what a source needs), `ingest/`, `stream_inbox/` | readiness, setup, screens |
| 5 Needs and readiness | What does this project, agent or source need, and is it met? | `builtin/readiness.py` | how setup asks |
| 6 Setup | Ask the person for what is missing | `project_setup.py`, `core/setup/` | – |

Layer 4 has its own inner line: source classes never import the runtime that syncs them
([source-contract-boundary.md](source-contract-boundary.md)).

Screens, CLI and SDK sit on top. Each of their changes ships in the phase whose answer it shows.
Two backend adapters also sit above the six layers. `builtin/connection_status.py` combines the Flowpad account,
harnesses, OAuth connections and API-key Credentials into the list shared by all three clients.
`builtin/credential_sweep.py` audits stores across Credentials and data sources.

## The plan

Each phase needs the owner's go. Phase 0 cleared the ground, 1 to 6 build the layers in order, 7 to 9 add to them.

### What exists today, by layer

| Layer | Works, keep | Has a gap (fixed in phase) |
|---|---|---|
| 1 | source families and capabilities, conformance kit, driver manifest, one need shape, sign-in methods, `SignInRefused` | – |
| 2 | connect, test, token refresh, Google scope groups on the hub | coverage ignores the group (2); disconnect never reaches the hub (2); one account per provider (7) |
| 3 | declare in a project, stores, vaults, sealed sharing, values for agents and terminals | no list of what is missing (3); a running agent cannot load (8); web apps and compute ops get nothing (8) |
| 4 | driver loader, scope (Me or project), one source per account, sync and cursor, limits and Stop, reflection, write-back, StreamInbox, webhooks, hub routes, send and reply, pause, deployed sources | Gmail for Me cannot reach Google sign-in (5); a refused poll shows text, not Connect (5); delete leaves files behind (5) |
| 5 | deploy check; an agent's and a source's `dependencies` are read by one function | a requirement loses its group (4); two readiness functions (4) |
| 6 | project setup run, skip, steps | Me sources (6); one step per provider (6); optional connections lost (6) |

### The phases

Size: S, M, L.

#### Phase 0: clear the ground (done, December 2026)

| # | What holds now |
|---|---|
| 0.1 | A Credential's file holds its `signin_methods`, never the view computed from them (`authored`, `credential_spec.py`) |
| 0.2 | A source whose store keeps a dataset's rows asks for its write scopes and its row scopes |
| 0.3 | Setup deletes only a Credential marked `derived`: one it declared for a source. An oauth Credential from before the mark is the project's own |
| 0.4 | One token read, `token_for`, always refreshed. With `group` it reads that group's token, on a deployed machine too |
| 0.5 | A page could read secret values with its own key. The two routes that answer a value now take only the CLI, the SDK and agents (`page_state.machine_only`) |
| 0.6 | A finished sign-in carries its group and the screen that asked, so Drive never completes a waiting Gmail |
| 0.7 | `ingest/http.py` is gone |

Left for phase 2: a second computer of the same person does not find a group's token the hub holds, because the
hub's list does not say which groups it holds. The person signs in there once.

#### Phase 1: shapes (done, December 2026)

| # | What holds now |
|---|---|
| 1.1 | `ConnectionRef {provider, group, account}` (`connection_need_spec.py`); `token_name` is the one rule for a group's stored token. `account` stays empty until phase 7 |
| 1.2 | A Credential may have one sign-in method. A connection method may list the one variable its login fills |
| 1.3 | `satisfied_method(spec, held, covered, choice)` (`credential_spec.py`): the method met, else what the one to offer lacks. Nothing calls it yet: phase 3 moves status, load and setup onto it |
| 1.4 | `of_driver` reads every entry of a driver's `dependencies`, with its optional mark; a permission's scopes join the entry declared for that connection |
| 1.5 | A setup row holds its need as a `RequirementSpec` with provider, group and scopes |
| 1.6 | `SignInRefused` (`sources/errors.py`), an `AccessDenied` that names the connection, the scopes it lacks, or the Credential. Drivers raise it from phase 5 |
| 1.7 | `tests/unit/test_layer_imports.py` started with 23 upward imports in `tests/unit/layer_imports_up.json`. A new one fails the test. Remove each fixed import from the list. |

A Credential file with sign-in methods is written as schema 3, which an older Flowpad refuses instead of
asking for every value; one without methods is still written as 2.

Still open for later phases: a requirement still loses its group (4.1), and project setup still drops the
optional mark when it collects needs (6.3).

#### Phase 2: connection, by group (done, December 2026)

| # | What holds now |
|---|---|
| 2.1 | `union_providers` keeps the hub's `oauth_groups`, whichever row wins |
| 2.2 | `coverage(rows, provider, scopes, group)` (`core/connections/specs.py`) answers connected, partial, needs_reauth or missing; Credential status, readiness and `flow connections test` ask it |
| 2.3 | Connect, test and disconnect take a group. Disconnecting a group deletes only its token here and asks the hub to drop only that group's (`hub_disconnect`); Drive stays when Gmail goes |
| 2.4 | The connection list has one row per provider (its default group) and one per further group the hub lists ("Google — Gmail"), each with its own state. The Connections screen shows them; a group row has no project placement |
| 2.5 | `Connection.group`, `Connection.disconnect()`, `get_connection(..., group=)`; `flow connections connect --group --scope --reauthorize`, `test --group`, `disconnect [--group]`. The list prints `google:gmail` |

Not done here:
- 2.6: `ConnectButton` (`ui/src/components/oauth/`) is the one button; `ConnectGithubButton` wraps it. The ask
  block and the source setup dialog share its hook (`useProviderSignIn`) and draw their own waiting text; the
  Connections screen's rows still connect through `useOAuthConnection`.
- 2.7 done in the hub (2026-12-17), widened 2026-12-20: `flowpad/hub/tests/unit/test_shipped_scopes_are_offered.py`
  reads every shipped driver and Credential of the desktop wheel and fails on a scope the hub's sign-in for that
  provider and group does not offer (providers the desktop signs in to itself are skipped).
- A Credential's sign-in method is a use point like a driver's dependency: `signin.connection.scopes` is sent on
  connect (`wanted_scopes`) and checked by setup. Slack's declares its 14 permissions; the own-app manifest reads
  the same list. The hub checks a client's scopes against the parameter the provider names
  (`client_scopes_extra`: Slack's `user_scope`) and refuses one it does not offer with `scopes_not_offered`; the
  desktop says that as the third answer, "The <provider> sign-in cannot give X. Use another way to connect."
- A grant is stored one scope per entry: GitHub and Slack answer theirs comma-separated, Google space-separated
  (hub `EnvVar.oauth_granted_scopes`, desktop `granted_scopes`).
- Live on the local hub (2026-12-21): Drive, Gmail, Calendar, GitHub and Outlook sign in and pass their check.
  Teams needs a Microsoft account with a Teams license; Slack needs the local hub's Slack app's own workspace.
- Two older checks of a token's own grant (`provider_registry.missing_scopes`, the data source's) still count an
  unrecorded grant as covering. They go with phases 3 and 5.
- A second computer still does not see a group's token the hub holds until it signs in there once.

#### Phase 3: Credential and load (backend done, December 2026)

| # | What holds now |
|---|---|
| 3.1 | Credential status asks `satisfied_method` for a Credential with sign-in methods; the row (and setup's) carries its verdict, `signin`: the method met, else the one to offer and what it lacks. `missing` lists that method's lack, not every way's members |
| 3.4 | `credential_service.load(project, names)`: `{values, missing: [{name, why}]}` |
| 3.5 | A sign-in method's variable loads as its connection's token (`token_for`, by group); not connected → missing, with the connect command |
| 3.6 | `flow secrets run` reads through `load` and refuses to start the command when a value is missing, naming each and why |

Not done here, moved on:
- The Credential screen reads `signin.met` when a Credential has sign-in methods, instead of recomputing the
  one-of rule. 3.2: the Credential screen draws one card per sign-in method (`CredentialStatusRowSpec.methods`), the met one
  checked, a connection one with its own Connect. 3.7, screen half: under the cards the variable list draws no
  "one of"; `ways` / `ONE_OF` still exist in the files until 9.1. They move
  to phase 6, which rebuilds setup's rows and reads `signin`.
- 3.3, a Credential for Me with no project: saving with `scope: user` already works; the screen's choice is phase 6.
- Readiness still names a ONE_OF group's values by `active_way` (`_needed_names`); it moves with phase 4.

#### Phase 4: needs and readiness (4.1 and 4.2 done, December 2026)

| # | What holds now |
|---|---|
| 4.1 | A connection requirement keeps its group from the driver's `dependencies` through readiness and setup: setup collects needs by (provider, group), so Gmail is a row of its own beside Drive, checked against its own grant |
| 4.2 | The optional mark survives into setup's requirement, and `ReadinessItemSpec.blocks` is false for an optional need: it is suggested, never a reason to refuse a deploy |

Still open:
- 4.3 done (2026-12-17): a project says what it needs itself in its `flow.json`, in the one dependency shape
  (`"dependencies": {"chat": {"connection": {"provider": "slack", "scopes": ["chat:write"]}}}`; `optionalDependencies`
  for a suggestion). Setup reads every entry that names a need and not a folder to fetch (`project_setup._own_needs`):
  a connection, a Credential by name, a tool. The row reads "for project", and Skip, always removes the entry. No
  separate `connections` list: the entry shape already existed and was only never read.
- 4.4, second half: a Credential holding none of its values, whose sign-in verdict names a connection, reads in
  readiness as that connection's need, with its connect command. The first half (an inline Credential becomes a
  real one) is dropped: since 5.2 creating a source declares no Credential, so there is no create to do it on. 4.5: the deploy gate has Connect on a connection not held on this computer; agents and
  projects already ask the one `readiness(agent, deployment, project=)`.
- 4.6 was done before.

**User gains:** deploy says exactly what is missing, with a button.

#### Phase 5: data source (5.4 and 5.5 done, December 2026)

| # | What holds now |
|---|---|
| 5.4 | A poll or send that raises `SignInRefused` sends the source to `setup` (`DataSource.sign_in_refused`), its need typed: the connection, its group, the scopes it lacks (`SetupNeedSpec.group`, `.scopes`). It is stamped `access_denied`, so setup asks that sign-in again. A plain `AccessDenied` (one item refused) stays a config error |
| 5.5 | A successful sign-in tells its listeners (`flows.on_connected`); `data_source.resume_waiting` re-verifies every source in setup waiting on that provider and group, so it runs without Verify |
| 5.7 | Done before |

5.6, Google first: the shared HTTP table (`sources/http.py`) returns `SignInRefused` for a 401, or a 403 short
of a scope, when the caller names its connection; Calendar, Drive and Gmail (the Gmail API, not an app password) name theirs; Slack does when the token in use is
its sign-in's (a pasted app or bot token stays a refused Credential). GitHub's pull requests name theirs. Other
drivers still say their own sentence.

5.9: `DELETE /data_source/{id}` and in-process callers share `DataSource.delete` (provider teardown, hub claims,
child rows, the row, its folder); before, the route skipped the provider teardown.

5.1: `DataSource.needs()` names the sign-ins a source reads through, one per (provider, group), from its
`dependencies` (`auth.connector` only for a driver that says nothing else). A new source's first need and whether
its setup is the person's alone both ask it. `_auth` stays for `credentials` (values), which phase 9 moves.

5.8 holds already: a dependency's `vars` maps the source's own key to the Credential's variable
(`ingest/credentials._declared`), so a source reads a value under its own name.

5.2: creating a source declares no Credential. A connection it reads through is derived from the source each
time setup is read, and goes when the source goes (approved 2026-12-17).

5.3 done (approved 2026-12-17): `credential_service.load` is the one read of a Credential's values. It reads a
variable the deployment points at a vault from that vault, the rest from where they are stored for the reader, and
the vault for what is still missing. A source's values come through it (`ingest/credentials._declared`); a store
bound to the source still answers first, and its sign-in (token, account, scopes) stays the source's own.
**Cost:** `flow secrets run` now also finds a value stored in the project's env, and a source missing a value asks
the active vault at each read.

Reconnect: a source whose sign-in was refused says Reconnect on its row, and its setup panel asks for the group the refusal named.

**User gains:** Gmail for Me works end to end, and a broken sign-in is one click to fix. The staging Gmail test
can be completed here.

The source's [states](data-sources.md#status-health-and-what-stops-a-poll) stay as they are, with one new
rule: a refused sign-in, or a missing scope, moves a source from `active` to `setup`.

#### Phase 6: setup (6.1 and 6.3 done, December 2026)

| # | What holds now |
|---|---|
| 6.1 | Setup's connection rows are per provider and group (since 4.1) |
| 6.3 | A connection every root marks optional is setup's suggestion (`required: false`): listed under `optional`, never counted toward "Setup required" |

| 6.4 (CLI half) | `flow project setup` prints each unconnected row's exact command, with its group and scopes (`command` in `--json`) |

6.5: two different Credentials (yours and the project's) declaring one variable name: setup's row says so and asks
for another name; saving already refuses it within one scope.

6.4, app half: an unconnected sign-in row in the setup dialog has its own Connect (`ConnectButton`, the row's
provider and group); granting re-reads the list.

6.2: one entry sets up a source, a project's or a person's own: `project_setup.start_source_setup(source,
project)` and `source_setup_run` (the run was already the same; the caller no longer branches).

Phase 6 has nothing left unstarted; the one Connect button (2.6) and the method cards (3.2) are in.

**User gains:** one setup that never sends you to another screen.

#### Phase 7: accounts, and `google`
Together, so people reconnect Google once. Desktop and hub release as a pair.

| # | Change | Size |
|---|---|---|
| 7.1 | The hub learns the account at sign-in and stores a token per account; local sign-in does the same | M |
| 7.2 | The desktop stores and reads by account; one list row per account | M |
| 7.3 | A source is tied to one account. Setup asks only when several match. The choice stays out of git | M |
| 7.4 | Old connections show "Needs reconnect"; reconnecting replaces them | M |
| 7.5 | The owner adds the new callback address in the Google console. Nothing else there changes | S |
| 7.6 | `googledrive` becomes `google` on hub and desktop, no alias; the old manifest row is deleted | M |

**User gains:** two Gmail accounts side by side.

7.6 done on both sides (approved 2026-12-17), not released: the hub plugin is `flowpad/plugins/google`, its callback
`…/oauth/google/callback`, its tokens `GOOGLE_OAUTH_USER_TOKEN` / `GOOGLE_GMAIL_…` / `GOOGLE_CALENDAR_…`; the desktop's
`hub_name` alias is gone. At its first start the new hub removes the `googledrive` manifest row and every token stored
under the old name (`google_connector_migration`), so each person signs in to Google once more. **Release order:** the
owner adds the callback address in the Google console (7.5), then hub and desktop ship together.

7.1 (hub) and 7.2 done, not released. The hub asks the provider whose account a sign-in was and keeps one token per
account: the first under the group's token name, a further one as `<name>__ACCT_<hash>`; its catalogue row lists them
in `oauth_accounts`, and `status` / `test` / `disconnect` take `?account=`, `auth` takes `?add_account=1`. On the
desktop `resolve_group(provider, group, account)` names the account's token here and on the hub (an account is named
by its key or its address; none named is the first), `token_for` / `credential_for` take `account=`, the Connections
list has one row per provider, group and account (`ConnectionSpec.account_key`, `identity`), with "Add another
account" in a row's menu, and `flow connections connect|test|disconnect` take `--account` (`connect` also
`--add-account`). 7.3, first half: a source is tied to an account by `DataSource.connection_account` (private to
this machine, never in git; `set_connection_account`), which its token read follows.

7.3 and 7.4 done, not released. Setup asks which account only when several are signed in where the source reads and
it is tied to none (`DataSource._which_account`: a `choose_account` need listing the addresses; the source setup
dialog shows one button per address and sets up again). A copy of a token the hub now keeps under another name
(a connection made before 7.6) reads "Needs reconnect" in the Connections list and a new sign-in replaces it
(`hub_mirror.mirrors_another_name`). 7.1's local half is closed by removal (approved 2026-12-17): Google signs in through the hub only; a
`GOOGLE_CLIENT_ID` in the environment is ignored. **Left of phase 7:** 7.5 (the owner's).
**Cost:** a desktop that was not updated loses Google until it updates.

#### Phase 8: load everywhere

| # | Change | Size |
|---|---|---|
| 8.1 | `flow credentials load NAME` for a running agent. It prints names, never values | M |
| 8.2 | Claude picks the loaded values up in every later command; tokens refresh at each turn | S |
| 8.3 | Web apps get the project's Credentials at start | S |
| 8.4 | Compute ops, wizards, trigger scripts and workflow functions too | M |

**Limit:** a process already running cannot receive new values; it has to restart.

Done (shape approved 2026-12-17). 8.1: `flow credentials load NAME` (`credential_service.load_credential`) reads the
Credential's variables now and prints their names, what is missing with the reason, and the command to run with
them; it prints no value and writes nothing to disk. 8.2 is closed by that shape: an agent runs each command
through `flow secrets run NAME -- <command>`, which reads again every time, so a sign-in's token is fresh on every
run and nothing is kept between commands. 8.3 and 8.4: a web app's processes, a project's own compute op (so a
wizard's step and a trigger's script) and a workflow's function are started with the project's OWN Credentials
(`credential_resolver.project_own_env`), never a person's; one of Flowpad's own ops gets none.
**Cost:** a project's process now sees every Credential of its project, not only the ones it names.

#### Phase 9: remove the old

| # | Change | Size |
|---|---|---|
| 9.1 | `kind: oauth` Credentials go; a source that only needs a connection declares no Credential | L |
| 9.2 | Old-shape files are refused with a clear message and a Rewrite button per file | M |
| 9.3 | Hub routing, setup steps and messaging move out of `data_source.py`, as pure moves; it shrinks by about 40% | L |
| 9.4 | The upward-import list from 1.7 reaches zero | M |

9.1 done (approved 2026-12-17; the Rewrite below is the approved migration, one click per file). A connection is
never a Credential: what needs one names it (a driver's `dependencies`, the project's own `flow.json`, 4.3), and
setup builds its connection rows from those needs alone (`project_setup._connections`), one per provider and scope
group, titled from the provider registry. Gone: `declare_oauth`, the nine shipped `kind: oauth` templates, setup
reading `kind: oauth` rows, the Credential's `provider` / `scopes` / `optional_scopes` fields, and the Connections
list's rows for a sign-in a project declared but nobody holds (setup asks for those). A `credential.json` of
`kind: oauth` left from before is refused at load and listed with a Rewrite (`flow credentials rewrite <name>`):
the project's own becomes an entry of its `flow.json` naming the connection; one a source installed (`derived`), or
a person's own, is only removed. A row of that kind still in the index is never read (`credentials_in_scope`).
The provider's "manage access" link the template carried is now the provider's own (`LocalOAuthProvider.manage_url`),
and setup's connection row shows it.

9.2 done (approved 2026-12-17): a `credential.json` that marks its either-or on the variables (`required: ONE_OF`, no
`signin_methods`) is refused at load with the command that fixes it. `flow credentials rewrite <name>` (the Rewrite
button on the Credentials page, one row per refused file) writes the file as schema 3 with `signin_methods`; variable
names, labels and stored values are untouched. A form edit that sends only variables keeps the file's sign-in methods.

9.3 done (approved 2026-12-28): both rewrites run with nobody asked, whenever a project's credentials are read
(`credential_service.rewrite_older_files`, called by `credentials_status`). The Credentials page lists only a file
that could not be rewritten, with why and a Try again; `flow credentials rewrite <name>` stays as the retry by hand.
The page has two tabs: Connections (sign-ins and credentials, one table) and Environment (the env files a project
reads as one line of chips, and every variable in them as one table); the hub has Connections only.

9.3 done: a message channel's claim-routing reads moved to `builtin/message_channel_routes.py`
(`data_source` imports them back; the hub calls that fetch claims stay, tests patch them there). A source's sign-in
need builders (`connection_need` and its helpers) moved to `builtin/source_needs.py`, and the two boot sweeps
(split a retired list config, remove fileless rows) to `builtin/data_source_sweeps.py`. The setup steps of a message
channel moved to `builtin/source_setup_steps.py`, sending to `builtin/source_messaging.py` and the hub route reads
to `builtin/source_routing.py`; `DataSource` inherits the three, so callers did not change. Their routes (`route`,
`channels`, `set_route`, `probe_reach`, `add_route`, `step`, `send`, `reply`) moved to
`app/actions/source_route_action.py` and `source_message_action.py`. `data_source.py` went from 3,270 lines to
2,394: 27% less, not the 40% estimated; what is left (create and save rules, verify, the item routes) was not part
of this step.

9.4 done. Readiness sits above data sources (layers 4 and 5 swapped as approved 2026-12-17).
`tests/unit/test_layer_imports.py` checks absolute and relative imports between the mapped modules, including
the `credential_*`, `source_*` and `data_source_*` families in `builtin/`. The only recorded exception is kind
registration in `schema/data_spec/_kinds.py`. Its imports are listed in `tests/unit/layer_imports_up.json`.
What moved: what a source needs (`driver_of`, `requirements_of_source`, `requirements_of_dependencies`,
`connection_of`, `auth_of`) from `readiness.py` down to `builtin/source_requirements.py`; `prepare_tools` (installing a
deployment's tools) from `readiness.py` up to `project_setup.py`; a source's `setup` and `setup-run` routes from
`data_source.py` up to `app/actions/source_setup_action.py`. Earlier: `wanted_scopes` moved up from `core/oauth` to
`core/setup`; a folder's code hash is `utils/hashing.folder_code_hash`; the vault wizard builds its own `flow`
commands; the per-loop lock idiom moved to `flow_sdk/utils/loop_locks.py`, and `SecretStoreRef` to
`schema/data_spec/secret_store_ref_spec.py` (their old modules re-export them).

### Open decisions

| Before phase | Question | Recommendation |
|---|---|---|
| 1 | Older Flowpad versions misread new Credential files | Taken: schema 3 for files with sign-in methods (to confirm) |
| 2 | Connect Google with no group named | Refuse and list the groups |
| 5 | Delete a source: what about the Credential it created? | Ask |
| 6 | Same Credential in Me and the project | The project's wins; only different Credentials conflict |
| 7 | Slack, GitHub, Microsoft connections from before | Keep working, marked, until reconnected |
| 7 | Show the account's email in the connections list | Yes, on this machine only |
| 7 | Google through a person's own `GOOGLE_CLIENT_ID` | Removed (2026-12-17); it ignored groups |
| 8 | Do web apps get Me's Credentials? | No, only the project's |
| 9 | Rewriting old files is a migration | Only by a click, per file |

### Not included
Auth0 (untouched), moving Microsoft sign-in to the hub, new data sources.
