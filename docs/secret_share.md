---
id: 5e2949c7-827c-50f9-a25f-0a322d4c42f5
---

# Credentials and secrets

A **credential** (`Credential`) is a named set of environment variables: Gmail is `GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD`, a custom API key
is one variable. It is the **only** way a secret is declared. A declared variable
is injected into agent workers, terminals and compute-node commands; a value
nobody declares is never injected.

## Scope — where the declaration lives

A credential is a REPO folder asset, `agentic-assets/credential/<name>/credential.json`,
in one of the asset scopes Flowpad already has:

| Scope | Folder | Applies to |
|---|---|---|
| `project` | `<project mount>/agentic-assets/credential/<name>/` | processes in that project |
| `user` | `~/agentic-assets/credential/<name>/` | processes in every project on this machine |
| `system` | the shipped assistant project | nothing — a **template**, added to one of the scopes above |

A project credential travels with the project's repository; a teammate who opens
the project sees it as missing and fills in their own values.

Identity is a writable folder capsule (`.flow/capsules/identity.json`, UUID v4).
The shipped templates commit theirs, so every install indexes one row per template.

## Where the values live — a deployment's, never the credential's

A credential says WHAT is needed; each **Deployment** says WHERE its values live
(`Deployment.secrets`, a `DeploymentSecretsSpec`): a `store`, per-variable
`exceptions`, extra `require`d variables and `protected`. The env var NAME is the
key in every store. **This computer** is one Deployment per instance
(`Deployment.this_computer()`, the local ComputeNode's own placement, environment = the
instance default): every process with no deployment of its own reads with its
binding — terminals, `flow credentials`, project setup — and an agent's local
deployment with no binding inherits it. Deployment == environment: there is no
separate environment asset.

Both local stores are [`SecretStore`](snippets/secret-stores.md) types; a store
with no config is completed per credential scope and the deployment's
`environment` (`credential_store.secret_store_ref`, the ONE place a scope, a
variable and a deployment become a store config):

| store | `development` | a named environment, e.g. `production` |
|---|---|---|
| `env_file` (default) | `<scope root>/.env.local` | `<scope root>/.env.production.local` |
| `vault` | `credential.project.<pid>.VAR` / `credential.user.VAR` | `credential.production.project.<pid>.VAR` |

A remote store (GCP Secret Manager, the hub store below) is used as configured. A credential that
names an `lm_provider` is one key, always the vault entry `lm_api.<provider>`
that the funding resolver reads, user-scoped, with no per-environment value
(deployments are hub-funded). A project's vault entry never answers for another
project. `credential_store.Placement` is a deployment's binding plus its
environment; `spec.secret_store(deployment)` builds the store a deployment keeps
a credential in.

This computer keeping `DATABASE_URL` in the vault, everything else in env files:

```json
{ "store": { "type": "env_file" }, "exceptions": { "DATABASE_URL": { "type": "vault" } } }
```

A `credential.json` written before 0.2.178 said this itself (`value_store`,
`environments`). It still loads — `CredentialSpec` drops the keys on read — and
the first boot moves them onto the deployments and strips the file
(`migration_2026_09_credential_stores`): `vault` becomes an exception on this
computer, `environments.<E>` becomes the binding of every deployment in `E`, an
`E` no deployment names is reported (its values stay put).

`.env.local` rules (`flow_sdk/builtin/env_local_store.py`): inside a git work
tree the file is excluded by git before a value is written, and a committable
file (tracked, or re-included by a negation) refuses the write with a
`block_code`. Outside a repo — a home folder — nothing is added to any
`.gitignore`. Flowpad removes a line only when the credential that declares it
is deleted, and then only that variable's lines (see [Deleting](#deleting--nothing-left-behind)). The same rules
apply to every environment's file; the ignore line appended is that file's own
name, so a project ignoring only `.env.local` still protects `.env.production.local`.

Where a process reads (`credential_resolver.placement_for`): the Deployment it
was created under, else this computer. A data source reads where the Deployment
that answers it keeps values (`placement_for_source`: its `answer_place`, else
the deployment this process serves, `FLOW_DEPLOYMENT_ID`, else this computer) —
a source syncing on a production box reads production values. A named
environment's env file is read with `dotenv_values`, never loaded into the
backend's own environment.

## A cloud deployment — the hub store, placement, authorization

A cloud deployment keeps its values in the **hub store** (`flow_sdk/secrets/hub.py`,
store type `hub`, config `{deployment_id}`): the confidential env vars of the hub's
Deployment row, values in the hub's SOD (`deployment_<VAR>_<id>`). A laptop writes and
lists them by name and never reads one back (`load` returns nothing). Planning a cloud
placement gives it that store (`Agent.plan_deployment(environment)` →
`POST agent/<id>/plan_deployment`: the hub's row, found or created with no machine yet,
adopted here). Every write, delete, placement and token handed out is audited on the hub
(`SecretEvent`: who, which deployment, which name, when — never a value).

**Use mine** (`readiness.use_mine`, which copies through `credential_service.copy_mine`, `POST …/credentials/use-mine`,
`flow credentials use-mine <deployment> [--name VAR]`) copies this computer's values into
a deployment's store — by default what its agent needs and the store lacks (per variable:
a value the store holds, such as the webhook URL the hub stored for the deployment, is never
replaced). Values move
machine → hub and are never shown; the answer is names: `copied`, `not_here` (this
computer has none either) and `hub_funded` (an `lm_provider` key is never copied — a
deployment is hub-funded). A `protected` deployment refuses: its values are entered
directly.

**Placement** — the hub puts the store's values on the deployment's machine
(`hub app/services/deployment_secrets.place_secrets`) with the compute-node tools: the box
hands out a private drop folder (`POST credentials/drop`, 0700), the hub writes one JSON
file there with the provider's file API, and `POST credentials/place` reads it, deletes it
at once and writes the values where that machine's own lookup reads them
(`credential_service.place_values`: one write per store, 0600, git-excluded), then verifies
every source on the machine whose driver reads a placed name — a source that arrived with the
project waits in setup for this machine's own account, and on a deployment's machine that
account IS the placed values (`verified: {source: "ready" | detail}`, reported, never fatal).
A value never rides a box call's body — that is a curl argument. The machine IS the deployment: it places
at its row for the deployment's id, else its own placement, always in the environment the
hub sends, which becomes the instance default; a name nothing on the machine declares is
declared from its shipped template (else a bare credential) under the name the agent's
requirements give it. The hub places on deploy, redeploy, update and resume, and re-places
one name when it is written while the machine runs; it wipes (`credentials/unplace`) before a
user pause and on a store delete. An automatic pause on the provider's idle timeout cannot be
intercepted — its snapshot keeps the file until the machine is destroyed. The agent itself
(a model with a shell) can read what is placed; only what its store holds is placed.

**Authorization** — a cloud machine uses a person's OAuth connection only if its owner
authorized that provider for THAT deployment (`Deployment.authorize(provider, permissions)`,
`revoke(provider)`; hub `DeploymentAuthorization`). The machine then asks the hub for a
fresh token as its node identity (`GET compute_node/<id>/connection-token/<name>`, answered
only for the key bound to that machine and only while authorized; `hub_oauth` does this on
a box); the refresh token never leaves the hub, nothing is cached on the machine, and
deleting the deployment revokes every authorization. `Deployment.secrets_inventory()`
(`GET deployment/<id>/secrets`) lists each stored name with its last write and placement and
the authorizations — names only; the cloud place's **Secrets** tab shows it.

## An agent's project — one secret store, every placement

The **names** are the project's Credential assets (`agentic-assets/credential/<name>/credential.json`, value-free);
an agent requires them by name in `agent.json` `dependencies` (`{"e2b": {"credential": "e2b"}}`). The **values** live in one place: the project's
secret store on the hub (the Project row's env vars, `project/<id>/env-var`, `builtin/project_secrets.py`) —
write-only, read back as names; the owner and project admins write it. A deployment may override a value on top
(its **Settings**, under Credentials: Change / Reset to project).

Every placement of the agent — deployments, private placements, invite and visitor boxes — gets the project's
values for its required credentials plus its own overrides. On the machine, `credential_service.place_values` files
them under the project that declares them: the hub's project id when this machine knows it, else the deployment's
main agent's project, else the one local project whose Credentials declare the names. A deployment on this
machine's own node resolves as this computer (`Placement.of`). Processes read the values at spawn.

The agent's **Settings**, under **Environment** (also on the hub page, which finds the project from the agent's hub
repo), has a row for each required credential — set, and on how many of its machines — with Declare, a write-only Set
value / Change and Use mine (`POST project/<id>/secrets_use_mine`); changing the value of an agent with machines asks **Update all machines** or **Only new machines**
(`project/<id>/credentials-changed`). A required credential the project does not declare is a project setup issue.

The agent knows its credentials by name only: `flow credentials list [--text]` (name, variables, available) and a
**Credentials:** block in the worker's system prompt — never a value.

Limitation: a new invite box is placed before its project is cloned, so its values land in the catch-all
`deployment-secrets` project until they are re-placed (Update all machines).

## Between people — the project's vaults

A credential's values travel from one person to another ONLY through one of the project's **vaults**:
`secret_vaults` in `project_manifest.json`, each a named group of secrets in one **secret manager**
(`{manager, config}` — an installed `agentic-assets/secret_manager/<name>/`, e.g. `gcp` or
`onepassword`; the hub vault is not offered yet). A vault names a place, never a value, and travels
with every clone; `credential_store.vaults_of(project)` is the one reader. Each variable may carry a
**secret ref** (`vars.<VAR>.secret_ref` = `{vault, key}`) — where its value lives. A process still
gets its deployment's binding (above) in its environment, plus the variables its deployment points at a
vault (`FLOWPAD_VAULT_REFS`, read when the process starts); a ref is what `read_from_vault` reads a
missing variable from (the active vault, below).

- **Publish** (`credential_service.publish`, `flow secrets publish`,
  `POST …/credentials/publish`): this computer's values into a vault; a variable with no ref gets `{vault, key: VAR}`.
- **Fetch** (`credential_service.fetch`, `flow secrets fetch`, `POST …/credentials/fetch`): each variable's value from the vault
  its ref names into this computer's store, through the same writer as `set` (so the `.env.local`
  rules apply). Answers `{fetched, missing, denied, vaults}`; refuses with `no_vault`,
  `unknown_vault` or `needs_connection` (a `denied` vault is reported, the rest still fetched).
- **Project setup** fetches first: with a vault, every credential pack starts with a
  `fetch-<name>` step on the pack's own check, so a full fetch skips its questions.
- **Sharing** — the generic pre-share handler (`GET <type>/<id>/pre_share`, `Entity.pre_share`;
  `{needed: false}` unless a type says otherwise). A credential that holds values answers `needed`
  while a stored variable is not published to one of its project's vaults; the share dialog then
  shows that step first (add a vault, publish), before the standard dialog.
- **Receiving** — the generic receive handler (`TypeInfo.receive_handler` + the entity's
  `setup_on_receive`; it runs in Git mode too). A credential refreshes its project (pull, re-read its
  assets) so the manifest — and its vaults — is current, then opens; its page offers Fetch,
  or, with no vault its values point into, says so (`no_vault`) with **Report** (the ask-for-help path, `origin: credential`).
- **Access** is the secret manager's own and is project-wide: a denied fetch offers **Request access**
  through the same ask-for-help path, and the owner grants it in the store itself (GCP IAM
  `roles/secretmanager.secretAccessor`; a 1Password vault share). Flowpad grants nothing itself yet.

### The active vault — the one an agent reads from

`flow_sdk/secrets/active.py` answers "which vault applies here?" for any target. The person's own
**pick** for the project on this computer comes first (`set_vault_pick`: a project vault's name or
`global`, kept in `preferences.secrets.vault_pick` and never in the project; the footer's key menu
sets it with "Use here", and the answer says `picked`). With no pick, the most specific
scope wins (`SecretScope`): the **entity**'s own (`secret_vault()` on the entity — a credential names
the vault its variables point into), else its **project**'s default (`default_secret_vault` in
`project_manifest.json`, else the first of `secret_vaults` by name), else this instance's **global**
vault (`preferences.secrets.vault` in `preferences.json`, written by `set_global_vault`, which refuses an
unknown manager). `active_vault_of(target)` returns it as an `ActiveVaultSpec` (title, `usable` here,
`is_default`); it runs no manager, so reading it never raises an unlock prompt. `read_from_vault(names,
target)` is the read — never a write, each vault refused as `sealed` before its manager is asked. Each
name is read from the first place that points it at one of the project's vaults, under that place's key:

1. **The deployment's vault choices**, on the machine it runs on. The deploy dialog's "Set value → from
   a vault" sends `{VAR: {vault, key}}` with the deploy as the deployment's own `FLOWPAD_VAULT_REFS`
   value (`secrets/hub.py:save_vault_refs`, `VAULT_REFS_VAR`) — names only, placed on the machine like
   any other value; no project file changes and nothing is committed. A variable typed directly in
   the dialog drops its choice.
2. **The person's pick** on their own computer: it wins over a credential's own ref, as it wins over
   every other scope.
3. **The credential's `secret_ref`.**
4. Anything else: **the active vault**, under its own name.

A ref naming a vault the project does not declare is ignored; a name the chosen vault lacks raises
`MissingSecrets`.

An agent that lacks a secret in its environment reads it from there (the rule is in
`instructions/common.md`): `flow secrets run NAME[,NAME] -- <command>` hands the values to that one
command and saves nothing (a value stored here for the project is used first, then the vault: the one read,
`credential_service.load`, that a data source's values also come through). When the open vault holds **another**
value for that name, the one here is still used and the command warns on stderr, by name (`conflicts`):
`flow secrets fetch <credential>` takes the vault's, `flow secrets publish <credential> --vault <vault>` keeps this
computer's. A locked vault is not asked, and a data source's poll does not compare. `flow credentials load <credential>` prints which names a Credential gives and
that command, never a value; `flow secrets active` says which vault is in use and prints its manager's
own instructions (`agentic-assets/secret_manager/<name>/instructions.md`) — the same text a session
gets in its system prompt at launch (the `SECRET_MANAGER` layer, `docs/agent/system-prompt-layers.md`). `flow secrets vault default
<name>` names the project's default. `GET …/credentials/active?project_id=&target=<typeid>` is the same
answer over HTTP. `GET …/credentials/vaults` lists a project's vaults described (`rows`), the `global` one
and the `active` one in one answer; the footer's key chip (`useSecretManager`) renders it.

### Unlocked or locked — a manager's access

A manager's access on a machine is unlocked or locked. In code the two are `open` and `sealed` (`VaultAccess`; also
`not_installed` and `unknown`), and so are the CLI's answers and codes; a sentence a person reads says unlocked and
locked. 1Password locks itself 10 minutes after its last use, Google is unlocked while its sign-in holds. One value
carries it through every layer, `VaultAccessSpec` (`flow_sdk/schema/data_spec/secret_vault_spec.py`): `state`,
`can_open`, `can_close`, `detail`, and what a person needs to see beside the state:

| field | says | ends when |
|---|---|---|
| `waiting` | an unlock runs, the person is being asked | it ends, or it is cancelled |
| `failure` | why the last unlock did not work: `dismissed`, `timed_out`, `other` | the next unlock, or it opens |
| `denied` | this account may not read **this** vault | a read works, another sign-in, a lock |
| `account` | who is signed in, when the manager's cloud can say | sign-out |
| `sessions` | how many sessions were refused a value since it locked | it opens, or the session ends |

* **The store answers it.** Every `SecretStore` has `access()`, `open()` and `close()`; a local store is always
  open. A manager's store extends `ManagedStore` (`flow_sdk/secrets/managers.py`), which runs the commands its
  `secret_manager.json` declares: `status` (exits 0 while open, never prompts), `login` (opens it) and `close`
  (locks it; empty when the manager cannot). Why a `login` failed is the manager's own knowledge
  (`ManagedStore.why_not_opened`).
* **`flow_sdk/secrets/access.py` keeps it.** `access_of(vault)` asks, `change_access(vault, change)` opens, closes
  or cancels, `last_access(vault)` is the last answer and runs nothing. The answer is the sign-in's: vaults whose
  `status` is the same command share it, except `denied`, which is each vault's own.
* **One unlock at a time** (`flow_sdk/core/pending_change.py`, shared with [cloud accounts](cloud-drivers.md)): a
  second one joins the first, closing the window that asked does not stop it, and `cancel` stops
  waiting: a cloud's login is stopped, while a manager's own app keeps its question up, so its answer still counts and
  the next unlock takes the same question up.
* **A manager on a cloud has that cloud's one sign-in.** When `cloud_provider` names a cloud driver, unlocking the
  vault is the driver's login and locking it is the driver's logout, so the two always agree. A command that can sign the machine in runs inside `using(vault)`, which
  asks again after it, however it ended. When an answer changes, and when a vault is added, removed or picked, it
  says `secrets.changed` once, and the app reads the vaults again.
* **It is never polled**, because asking may count as a use and would hold 1Password open. A manager that locks
  itself declares `idle_seconds`; it is asked once, just after that long without a use.
* **Every description of a vault carries it.** `ActiveVaultSpec` has the manager's `icon` and `access`, the last
  answer (null: nobody asked yet), so `flow secrets active`, `flow secrets vault list` and `GET …/credentials/vaults`
  say the type and the state together.

`flow secrets status|open|close [vault]` and `POST …/credentials/vault-access {vault, scope, change}` ask, unlock
and lock (the route also takes `cancel`); with no vault they act on the active one, and `scope: global` names this instance's. When the person takes
longer to approve than a request waits, `flow secrets open` answers `waiting` (exit 1), the backend goes on, and the
footer turns when they approve. A read from a locked vault is refused (`flow secrets run` exits `sealed`, naming
`flow secrets open`), and the session that asked is counted in `sessions` until it opens. Opening it does not
continue that session by itself.

**What a person sees.** `ui/src/components/credentials/access-look.ts` is the one table that turns a state into a
dot, a word and at most one button, for vaults and cloud accounts alike:

| state | word | button |
|---|---|---|
| not installed | Not installed | Install |
| locked / signed out | Locked / Signed out, grey | Unlock / Sign in |
| the same, and somebody waits | Locked · 1 session waits, amber | Unlock / Sign in, the main button |
| waiting | Approve in 1Password / Finish in your browser | Cancel |
| unlocked / signed in | Unlocked / Signed in, green | none |
| denied | No access, and why | Request access |
| failed | Did not unlock / Did not sign in, and why | Try again |

One row draws it (`AccessRow`, as `VaultRow` or `CloudAccountRow`) in the footer's key menu, the credential page, a
conversation's credential popover, the deploy dialog and its settings, and the project's Customize page. Everything
else a vault can do is in the row's ⋯ menu. The footer icon is the active vault's manager: its logo in colour while
unlocked, grey otherwise, with a dot when it needs the person, a key when no vault is set.

**One holder per instance.** A manager's sign-in can belong to the process session that asked for it
(1Password's CLI does this), so every call to a manager is made by the instance's backend: status, open,
close, and the read behind `flow secrets run` (`POST …/credentials/vault-read {names}`; every other
vault route answers names). A wizard's commands stay in the session that runs the
wizard (`flow_sdk/core/compute/exec.py`), so its steps share one sign-in. Still its own session:
`flow secrets setup` typed in a terminal, which runs its wizard in that terminal.

**Who may read a stored value.** Two routes answer one: `vault-read`, and a connection's token
(`GET …/oauth/<provider>/token`). Both answer only a caller on this machine: the CLI, the SDK, an agent
(`page_state.machine_only`). A page shown in Flowpad, and the app's own window, get a 403: they run with a key
every other `/api` route accepts.

The `gcp` manager reads with this machine's Google **application default** credentials. The one Google sign-in
(`gcloud auth login --update-adc`) sets them together with the command line's own, replacing the ones that were there
(a quota project included). Locking the vault signs both out, in every terminal.

The `onepassword` secret manager (`agentic-assets/secret_manager/onepassword/store.py`) runs the `op` CLI as whoever is signed in
on the machine; a value never rides its command line (writes go as a JSON template on stdin).

## Between people — by secured transfer

Sharing a credential shares its description (which keys, how to set them up). Its VALUES go only when the
sharer checks **Share values** in the share dialog's first step (`Credential.pre_share` → kind `credential_values`)
and picks **Secured transfer** or **Secret manager** (above). Secured transfer needs no infrastructure:

- **Device keys** — each install holds an Ed25519 (sign) + X25519 (seal) key pair in the OS keychain
  (`Flowpad.ai.device_key/<instance>`), never in the vault or on the hub. Its signed public advert
  (`DeviceKeyAdvertSpec`, kind `secrets.device_key`) is published to the hub on every verified sign-in
  (`<user>/device_key`); preference `preferences.sharing.secure_receiving` (default on) — off withdraws it.
  Keys rotate every 30 days (or on demand, `credentials/sealed/publish {rotate}`); the new advert is countersigned by
  the old key, retired keys are kept until what was sealed to them expired (7 days).
- **Reading a member's key** — ONLY through a members action of an entity both share:
  `conversation/<id>/list_members/device_keys` (gated like `list_members`). Pinned on first use; a rotation is followed
  only through its signed chain, any other key change is refused (the member shows as unable to receive).
- **Send** — `credentials/sealed/seal` (a person's click only: refused with the CLI gate header or from a served app
  page): values read from this computer's store, sealed in memory for every recipient device
  (`flow_sdk/secrets/sealed.py`, `SealedValueSpec`), posted as a hub-only `sealed_value` message — names are inside the
  ciphertext, the hub relays opaque metadata.
- **Receive** — `credentials/sealed/incoming` lists this device's cards (names only); **Fill in**
  (`credentials/sealed/fill`) verifies the sender against the hub-stamped sender's pinned key, checks conversation,
  expiry and replay, decrypts in memory and writes through the credential writer with `literal=True` (a file value
  is never read as an `@path`) — only variables the receiver's own credential declares. Then a `sealed_ack`
  (no value); the sender deletes the envelope once every recipient answered.

- **A member with no key yet** (Flowpad not installed, or receiving off) gets no warning on the sender's side: the
  share posts a hub-only promise (`sealed_pending`: transfer id, recipients, expiry — no names, no values) and the sender
  records it (`pending.json`). The recipient opens the message → **Get the secret** (`credentials/sealed/get`) publishes
  their key and asks (`sealed_request`); the sender's Flowpad answers by itself — live, or on its catch-up after
  sign-in — sealing for the new device (`answers` the promise). Both steps leave a quiet `sealed_note` reply in the
  share's thread. A promise waits as long as a share (7 days).
- **Sent → Delivered → Validated, per receiver** — right after the values land (**Fill in**, or **Fetch** on a
  secret-manager share opened from the conversation: `credentials/fetch {conversation_id}`) the receiver's Flowpad
  runs the credential's own **test** (`credential_service.test_credential_spec`) and posts a second `sealed_ack`:
  `{outcome: "validated", test: ok|invalid|error|untested, at}` — the state only, never the detail (it may quote the
  provider) and never a value. Per receiver the latest stage wins (`filled` → `validated`; `declined` is final). The
  sender's card shows one line each: `invalid` = the provider refused the key (send a new one), `error` = their
  machine could not run the test, `untested` = no `test.json`. A secret-manager share is recorded by the sender at
  share time (`credentials/sealed/track` → `sent.json`, `route: "vault"`); both sides name it by
  `vault_transfer_id` — a digest of conversation + credential, so the hub never sees the name. A receiver on an
  older Flowpad sends only `filled`: shown "Delivered · not reported".
- **When the card is read again** — each read fetches the conversation's whole message list from the hub, so an open
  card reads only on open, on `sealed_values.changed` and when the hub or this page's connection is back
  (`credentialsService.onSealedChanged`, `cloudManager.onHubBack`); an ordinary message never makes it read.
- **CLI**: `flow credentials secure [--on|--off] [--rotate]` — receiving on this install and its key (id only).
  Sharing, filling in and getting values are clicks in Flowpad, never the CLI.

Code: `flow_sdk/secrets/sealed.py` (crypto, pure), `flow_sdk/secrets/sealed_transfer.py` (keys, hub, writer),
hub `flowpad/hub/builtin/device_key.py`. Tests: `tests/unit/test_secrets/test_sealed*.py`, hub
`tests/api/test_device_key.py`, end to end `ui/tests/hub/credential_secure_share_two_client{,.ui}.test.ts`.

## Resolution — what a process receives

`flow_sdk/builtin/credential_resolver.py`:

1. Credentials in scope: every `user` credential, plus the process's project's.
2. Per variable, a project declaration overrides a user one of the same name
   (status reports the user one as `shadowed_by`). Two credentials in one scope
   may not declare the same variable; saving refuses it.
3. The machine's attachment map (`ComputeNode.attached_secrets`) filters the set.
4. Each value is read from the store the process's deployment keeps it in;
   failures are logged by name and skipped. A named instance (`oss`, `dev-1`) keeps the user scope's
   `.env.local` in its own folder (`<instance_dir>/home/`) and only reads `~/.env.local` after it: a key stored
   for a test never replaces the person's. Nothing declared — the common case —
   returns before any deployment lookup.
5. An explicitly set process variable still wins (`setdefault`).
6. An agent whose `cli_options` set `ignore_user_env` gets none of this: its worker starts with no stored
   credential and only the OS part of the backend's environment (`OS_ENV` in `cli_worker_base_driver.py`).
   For an agent that only reads what someone else wrote (`contact_match`). Claude workers only.

Call sites: worker spawn (`apply_worker_secret_env`), terminals
(`shell._with_attached_project_secrets`), compute-node connector init
(`resolve_node_secret_env`).

## Operations

`flow_sdk/builtin/credential_service.py`, served as
`/api/v1/graph/compute_node/@local/credentials/...` by
`app/actions/credentials_action.py` and `credentialsService` in the TS SDK:

| Route | Does |
|---|---|
| `GET status?project_id=&deployment_id=` | every credential in user + project scope with per-variable presence and `store` at that deployment (default: this computer), every deployment to pick from, and each scope's env file keys — names only |
| `POST save` | create (in a scope) or update a credential, writing values FIRST so a refused value leaves no empty declaration; `store` (`env` / `vault`) makes the deployment keep its variables there, `deployment_id` names the deployment |
| `POST values` | set or rotate the values a deployment reads; empty values are skipped |
| `POST delete` | delete the credential's values from every store any known deployment keeps them in — vault entries and `.env*` lines — then the folder; the result reports each store (`CredentialDeletedSpec`) |
| `POST audit` | the leftover sweep over this instance's stores (`credential_sweep.sweep_local`) — names only |
| `POST use-mine` | copy this computer's values into a deployment's store (above) — names only |
| `POST drop` / `place` / `unplace` | on a deployment's machine, for the hub only: the drop folder, placing a dropped values file, wiping names |

Every entry point uses `save`: Connections → Add connection (catalogue templates
and **Custom credentials**), packing detected `.env.local` keys into one credential,
and the quick-create **Secret** tile.

## Deleting — nothing left behind

Deleting a credential (`credential_service.delete_credential`, `flow credentials
delete <name>`) forgets its variables in the store of every known environment
(`credential_store.forget_in`): vault entries and the variable's lines in each
`.env*` file — every other line is kept byte for byte. The result names each store
(`type`, `where`, `deleted`, `kept`, `error`). A store that fails or cannot be
read is reported, never skipped, and the credential is removed only when no store
still holds one of its values — otherwise it stays as the handle to retry.

Deleting a place removes what the hub holds for it. A **remote** `Deployment` or
`Agent` (`Entity.owns_hub_delete`) is deleted on the hub first; a hub refusal fails
the local delete (HTTP 502) and keeps the row. A local deployment's serving
process is stopped first. On the hub, `Entity.delete` deletes the stored secret
behind every confidential env var of the entity (an API key under the entity, an
OAuth token under the caller's copy; a ref row is someone's own secret and stays),
so an Agent's delete — its mailbox decommissioned first, its deployments and their
machines through the `is_child` cascade — and a Project's delete leave no stored
secret. A pause keeps the store (and wipes the machine, above). A cloud deployment's store is
reached by a credential's delete like any other: its local row names the hub store, whose
`forget` deletes each env var on the hub. Deleting the deployment revokes its authorizations.

**The leftover sweep** — `flow credentials audit --project … --agent … --deployment …
--name … [--root DIR] [--hub-root HUB_CHECKOUT] [--e2b]` (`builtin/credential_sweep.py`)
reads every place a value can live for what should be gone: the vault (the
project's `credential.` entries in any environment), `.env*` files, remote stores
data sources bind (e.g. GCP Secret Manager), the hub's own store through its
`python -m flowpad.hub.external_apis.sod.leftovers <id>…` script (a local hub
checkout; keys are `{type}_{name}_{id}`), and live e2b sandboxes labelled with the
agent (`source=agent-<id>`, read with `E2B_API_KEY`). Names only. Exit 0 clean, 1
on a leftover, 7 when a store could not be read — unchecked is never clean. The
hub and e2b legs run only in the CLI's own process, never in the backend.

## Permissions, requirements, readiness

A **permission** names what an asset needs to be allowed to do, by capability —
`permission.<provider>.<resource>[.<action>]` (`permission.google.drive.read`) —
declared by the asset that needs it with how it is granted
(`data_driver.json` `permissions`, a store's `permissions` ClassVar):
`oauth` (a connection and its scopes), `iam` (roles) or `api_key` (the variable
whose value grants it). Raw scopes (`auth.scopes`) stay the wire truth.
`flow_sdk/permissions.py` collects them — no provider name in generic code.

An agent's **requirements** (`AgentSpec.requirements`, `builtin/readiness.py`)
are what it needs anywhere — a credential is named by an explicit object
`{"kind": "credential", "name": "MY_API_KEY", "vars": ["MY_API_KEY"]}` (a bare string parses as kind
`variable`): the credentials its data sources read, their
permissions, each MCP server's `${VAR}`, and anything authored in its `dependencies` — kept on its row, never in
`agent.json`, and sent to the hub's row when it is published (`Agent.ensure_on_hub`): the hub places the project's
values on its machines by the variable names in them. **Readiness**
(`GET agent/<id>/readiness?deployment_id=`) answers per requirement at one
deployment: `verified` (an OAuth grant holding the mapped scopes), `declared` (a
value present — what a key allows cannot be checked) or `missing`, with the one
fix as a sentence and as a `remedy` a screen acts on (`use_mine`, `authorize`). At a cloud
deployment a value counts in its store, or in the project's hub store for a variable the agent reads (the hub places
it there), and a connection only when authorized for it — a credential whose method in use is a connection included.

A cloud deployment also gets one **funding** item, asked of the hub (`Deployment.funding()` →
`GET deployment/<id>/funding`). It names what pays for its model turns: its token allocation (the deploy
dialog's "Token allocation", `TokenAllocationSpec`), else the owner's capped default. A used-up limit makes the
item `missing`, and the fix names the limit. The item is asked at readiness only and never written into the
agent's requirements. Funding is **advisory** (`ADVISORY_KINDS` in `requirement_spec.py`): a `missing` funding
item never refuses a deploy — the deploy goes ahead, its readiness step ends with the warning, and the app shows
it once as a toast (the deploy dialog shows the item as a warning, not a cross). A hub that cannot answer blocks
nothing.
`flow project setup` folds the same per-source derivation (`--deployment` sets up a
deployment's values).

Credentials and variables are advisory too (`ADVISORY_KINDS`): a missing secret never refuses a deploy — the
readiness step ends with `Secret <name> missing` and the machine gets the value once it is set (the agent's
Settings > Environment, "Update all machines"). The deploy dialog shows one **Secrets** line (✓ / ⚠ missing) with Launch anyway. Readiness still
**gates a cloud deploy** on the remaining blocking items: `agent_cloud_deploy.run_deployment_steps` publishes, plans the
placement, and raises `NotReady` (HTTP 409, `code: not_ready`, with the readiness and the
planned deployment) before any machine is paid for; the hub checks the same names again
(`require`). The deploy dialog renders that refusal with Use mine per item and one Connect or Authorize per
connection, and "Publish anyway" sends the deploy again with `accept_missing`: it goes on, and its readiness step
says what it went without.
`flow agent deploy <agent> [--environment E]` exits 1 on it; `flow credentials check|set
--deployment D` and `flow credentials diff <A|here> <B|here>` (which names each holds) work on
one deployment's values.

## Status vocabulary

A credential is `connected` when every required variable (its own, plus what the
deployment requires) has a value in the store the deployment keeps it in,
`partial` when some do, `missing` when none do. A variable's `warning` is
`missing`, `wrong-store` when a value exists in the other local store of the same
scope — a value the process will not receive — or `unreachable` for a remote store
that could not be asked.

A present value is not a working one. A credential may declare a **test**:
`test.json` beside `credential.json` (a `CliOp`, read by `Credential.declared_test`) —
its own file so a Flowpad that predates tests never reads it — a read-only request run with the values in its
environment and the credential's folder as its working folder — exit 0 means the
provider takes them. `flow credentials test <name>` runs it and records the answer
on the row for this machine only (`test_result`: `ok` / `invalid` / `error`,
never in the file, every value scrubbed from the reason); `flow credentials check`
runs it too, so a setup step does not count a rejected key as done. The status row
carries `has_test` and the last `test_result`. A credential with no test gets one
written by an agent the first time someone presses Test (`cred-scan test <name>`,
contract and known endpoints in its `references/tests.md`); every later press runs
the test directly.
