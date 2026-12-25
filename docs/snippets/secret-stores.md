---
id: 6da42de9-2e3f-4175-b6b3-9a82a53d86f9
version: 68
---
# Secret stores

Every fence on this page runs in `tests/unit/test_secrets/test_secret_stores_snippets.py`; the
verbs underneath are pinned in `tests/unit/test_secrets/` and `tests/unit/test_connection_access.py`.

A **`SecretStore`** is a place secret values live, the way a `DataSource` is a
place records come from. Like a data source, a store is **a type plus its
config**. It exposes **`load`** and **`save`**, and it can prove it holds what a
consumer needs (**`validate_keys`**).

## The pattern

Everything that needs access — a data source, a credential, a spawned process, an
external store — follows the same three steps, for **both** kinds of access:

| step                                       | secrets (named values)                                                 | connections (accounts)                                                                                          |
| ------------------------------------------ | ---------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| 1. **The consumer declares what it needs** | `source.credentials.names()` → `["GMAIL_ADDRESS", …]`                  | `source.connections.names()` → `["google"]`                                                                     |
| 2. **The provider is got and checked**     | `store = await SecretStore.get()` · `await store.validate_keys(names)` | `google = await Connection.get("google")` · `await google.validate_scopes(source.connections.scopes("google"))` |
| 3. **It is bound to the consumer**         | `await source.set_secret_store(store)`                                 | `await source.set_connection(google)`                                                                           |

When the consumer opens, it loads its names from the bound store and its token
from the bound connection. A binding is **saved on the data source row**, so the
heartbeat's sync, a webhook and an outbound send — which receive only the row —
read with what was bound.

A connection is an account, not a store: it holds one grant and hands out a
token; a store holds named values. They never mix — a store never keeps a
connection's token as one of its secrets.

## The API in one place

| call                                           | returns / does                                                           |
| ---------------------------------------------- | ------------------------------------------------------------------------ |
| `await context.current_project()`              | the project of the working directory (nearest folder up), or `None`      |
| `project.env_file_path(environment)`           | that project's env file for an environment                               |
| `await SecretStore.get()`                      | the default store: `env_file` on the current project's `.env.local`      |
| `await SecretStore.get(type, config)`          | a store of that type, configured                                         |
| `await store.load(names)`                      | `{ENV_VAR_NAME: SecretStr}` — a missing name is absent                   |
| `await store.save(values)`                     | writes `{ENV_VAR_NAME: str or SecretStr}`; an empty value is skipped     |
| `await store.names()`                          | the names the store holds — never values                                 |
| `await store.validate_keys(names)`             | nothing; raises `MissingSecrets` naming what the store lacks             |
| `await store.forget(names)`                    | `(deleted, kept)` — vault entries and env file lines go; others stay     |
| `store.ref`                                    | the store as a value (`{type, config}`) — what a binding saves           |
| `await Credential.get(name, project=None)` | the credential with that name                                            |
| `await spec.secret_store(environment)`         | the store `credential.json` names for that environment                   |
| `await DataSource.get(name)`                   | the one data source instance with that name                              |
| `consumer.credentials.names()`                 | the names a data source or credential needs                              |
| `await source.set_secret_store(store)`         | binds the store the source loads from, and saves it                      |
| `await Connection.get(provider)`               | the held connection; raises `NotConnected` when there is none            |
| `await connection.validate_scopes(scopes)`     | nothing; raises `MissingScopes` naming the scopes the grant lacks        |
| `await connection.connect(reauthorize=False)`  | runs the provider's flow; `reauthorize=True` consents again over a grant |
| `consumer.connections.names()`                 | the providers a data source or store needs                               |
| `consumer.connections.scopes(provider)`        | the scopes it needs from that provider                                   |
| `await source.set_connection(connection)`      | binds the account the source acts as, and saves it                       |
| `await source.open()`                          | the source for reading (`live.pages()`, `live.items()`, `live.source`)   |

One verb for lookups — `get` — on every class, always awaited. A credential is
resolved by project, then the user scope ([§2](#how-get-resolves-a-name)); a data
source by its name across the instance; a connection by provider for the current
user ([§6](#6-connections--the-same-pattern-for-accounts)); a store by type and
config, or the default.

## Store types

These ship (the last from the `gcp` secret manager asset):

| type                 | config                                   | where a value lives                                                                                                                                           |
| -------------------- | ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `env_file`           | `env_file_path` — the file to read/write; `fallback_paths` — read-only files tried, in order, for a name it lacks | that file, one `NAME=value` line per variable                                                                                                                 |
| `vault`              | `prefix`, `entries` — the entry names    | the per-instance encrypted store, `<prefix><NAME>` or `entries`                                                                                               |
| `gcp` (a secret manager asset) | `project`, `prefix` | the secret `<prefix><NAME>` in that GCP project, latest version — read with a bound `google` connection ([§6](#6-connections--the-same-pattern-for-accounts)) |

`SecretStore.get()` with no arguments is `env_file` on
`project.env_file_path()` for `await context.current_project()` — the
`.env.local` at the root of the working directory's project — reading after it
the env files the project declares (`env_files` in
`agentic-assets/project_manifest/project_manifest.json`, project-relative, e.g.
`backend/.env`; set from the Credentials screen's `+`). A declared file is read,
never written or forgotten from. With no current project it raises
`NoCurrentProject`: there is no default file to guess.

The config says **where**; a store never infers anything from a scope or an
environment. Whoever asks for a store resolves the path or prefix and hands it
over — or takes the default. A misspelled config key is refused, and another
type registers with `register_store(cls)`.

**Is it open?** `await store.access()` says whether this machine can read the store now (`VaultAccessSpec`), and
`open()` / `close()` change it. `env_file` and `vault` are always open; `onepassword` and `gcp` ask their manager's
own command line ([secret_share](../secret_share.md#unlocked-or-locked--a-managers-access)).

**The connecting key is the environment variable name.** Every store is keyed by
`ENV_VAR_NAME`; how a store spells that key internally (a file line, a vault
entry) is its own business. `load` returns a dict of names and `save` takes one,
so **env vars are the common currency**: moving values between stores, or into
a process, is a dict.

## 1. A store: load, save, validate

```python
from flow_sdk.secrets import MissingSecrets, SecretStore

store = await SecretStore.get()  # current project's .env.local
await store.save({"DATABASE_URL": "postgres://localhost:54322/dev"})

values = await store.load(["DATABASE_URL", "SENTRY_DSN"])  # SENTRY_DSN was never saved: absent
values["DATABASE_URL"].get_secret_value()

await store.names()  # ["DATABASE_URL"]

try:
    await store.validate_keys(["DATABASE_URL", "SENTRY_DSN"])
except MissingSecrets as e:
    e.missing  # ["SENTRY_DSN"] — names only
```

The other store type, and a named environment — only the config differs:

```python
from flow_sdk import context
from flow_sdk.secrets import SecretStore

project = await context.current_project()

vault = await SecretStore.get("vault", {"prefix": "credential.user."})                                 # credential.user.<NAME>
prod = await SecretStore.get("env_file", {"env_file_path": str(project.env_file_path("production"))})  # <mount>/.env.production.local
```

`save` keeps every rule the stores had before: a value lands in an env file only
once git excludes that file (a tracked file is refused); a vault write needs the
vault enabled; empty values are skipped, never cleared.

## 2. A credential's store is the deployment's

```python
from flow_sdk.builtin.credential import Credential
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.schema.data_spec.deployment_secrets_spec import VAULT

spec = await Credential.get("database")  # the current project's, else the user scope's
names = spec.credentials.names()             # ["DATABASE_URL"]

production = await Deployment.get_by_id(production_id)  # a deployment in the production environment
await production.keep_in(names, VAULT)                  # it keeps these values in the vault
prod = await spec.secret_store(production)              # that store, for this credential's scope
await prod.save({"DATABASE_URL": "postgres://pooler.hosted.example/prod"})
await prod.validate_keys(names)
```

A credential says WHAT is needed, never where its values live — a deployment
does. `spec.secret_store(deployment)` (default: this computer) builds the store
that deployment keeps this credential's values in, so there is nothing to bind.

### How `get` resolves a name

`Credential.get(name, project=None)`:

1. **`project`** **given** — that project's credential named `name`; if it has
   none, the user scope's (step 3).
2. **`project`** **omitted** — the current project, `await context.current_project()`,
   and the same lookup as step 1.
3. **User scope** — `~/agentic-assets/credential/`, which every project on this
   machine sees.

A project credential wins over a user one of the same name. Shipped templates
are never returned. Two failures, both raised rather than guessed:

```python
from flow_sdk.builtin.credential import CredentialAmbiguous, CredentialNotFound, Credential

spec = await Credential.get("database", project=other_project)  # a specific project instead of the working directory
try:
    spec = await Credential.get("stripe")
except CredentialAmbiguous as e:  # more than one credential named "stripe" in the scope that answered
    e.candidates                  # their typeids — pick one with Credential.get_by_id(...)
except CredentialNotFound:        # neither the project nor the user scope declares it
    ...
```

With no current project (a script outside any project folder), only step 3 runs.

`DataSource.get(name)` is simpler: a data source is not project-scoped, so the
name is looked up across the instance — `DataSourceNotFound` when no instance has
it, `DataSourceAmbiguous` (with `candidates`) when several do.

### Where a credential's store points

Each Deployment carries its binding (`Deployment.secrets`, a `DeploymentSecretsSpec`):
a `store`, per-variable `exceptions`, extra `require`d variables and `protected`.
An agent's local deployment with none reads **this computer**'s
(`Deployment.this_computer()`), which every process without a deployment of its
own reads too. `credential_store.secret_store_ref` is the only place a scope, a
variable and a deployment become a config:

| store (no config)       | config it passes to `SecretStore.get`                                                                                 |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `env_file`              | `env_file_path`: the scope root's `.env.local` (`development`) or `.env.<env>.local`; in `development`, `fallback_paths`: the project's declared `env_files`, or, for the user scope of a named instance, `~/.env.local` |
| `vault`                 | `prefix`: `credential.project.<pid>.` / `credential.user.`, with `<env>.` after `credential.` for a named environment |
| any, + `lm_provider`    | `entries`: the one `lm_api.<provider>` entry, whatever the variable is called                                         |

A store with a config of its own (a GCP Secret Manager project) is used as is.
This computer keeping `DATABASE_URL` in the vault, everything else in env files:

```json
{ "store": { "type": "env_file" }, "exceptions": { "DATABASE_URL": { "type": "vault" } } }
```

A `credential.json` written before 0.2.178 said this itself (`value_store`,
`environments`); it still loads, and the first boot moves those keys onto the
deployments (`migration_2026_09_credential_stores`).

## 3. Env vars — what a process receives

```python
import os

from flow_sdk import context
from flow_sdk.builtin.credential_resolver import placement_for_deployment, resolve_attached_secrets

project = await context.current_project()
env = dict(os.environ)
placement = await placement_for_deployment(production_id)          # where that deployment keeps values
secrets = await resolve_attached_secrets(project, placement=placement)  # each credential → its store → load
for name, value in secrets.items():
    env.setdefault(name, value.get_secret_value())  # an explicitly set variable still wins
```

`resolve_attached_secrets` stays the one entry point for a spawn (worker,
terminal, node command). Inside it is the same pattern per credential:
`spec.credentials.names()` → its store → `load`, with every store read once
(the vault is decrypted once, however many credentials use it).

## 4. Moving values between stores

```python
from flow_sdk import context
from flow_sdk.builtin.credential import Credential
from flow_sdk.secrets import SecretStore

project = await context.current_project()
spec = await Credential.get("database")
names = spec.credentials.names()

dev_file = await SecretStore.get()  # current project's .env.local
dev_vault = await SecretStore.get("vault", {"prefix": f"credential.project.{project.id}."})
await dev_file.validate_keys(names)
await dev_vault.save(await dev_file.load(names))  # development: env file → vault

prod_file = await SecretStore.get("env_file", {"env_file_path": str(project.env_file_path("production"))})
await prod_file.save(await remote.load(names))  # later: fetch → env file (`remote`: §6)
```

`save` takes what `load` returns — `SecretStr` values are unwrapped, never
written masked. The last line is the planned "fetch secrets → env file → load
env" flow: a named environment's env file is exactly what a fetch writes, and a
spawn reads it with `dotenv_values` — never `load_dotenv` into the backend's own
environment.

## 5. Data sources — the same key

A data source names the variables it needs in its manifest:

```json
{ "name": "gmail", "dependencies": { "gmail": { "credential": "gmail", "vars": { "GMAIL_ADDRESS": "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD": "GMAIL_APP_PASSWORD" } } } }
```

```python
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.secrets import SecretStore

source = await DataSource.get("work gmail")  # the one instance with that name
names = source.credentials.names()           # ["GMAIL_ADDRESS", "GMAIL_APP_PASSWORD"] — from the manifest's dependencies

store = await SecretStore.get()       # default: the current project's .env.local
await store.validate_keys(names)      # MissingSecrets if the file lacks any
await source.set_secret_store(store)  # saved on the row: every sync reads this store

async with await source.open() as live:  # open() loads `names` from the bound store into the binding
    ...
```

What a source reads, per shape of the dependency it signs in with — its driver's first entry, or its own entry of the same name (`declared_dependencies.sign_in_of`, then `ingest/credentials.resolve_credentials`). A driver file that still writes `auth` is refused; the names below are the shapes a dependency takes:

* **an inline Credential of plain variables** — the names, from the bound store. Unbound: the source's own project
  (its owning agent's, else the one it was created in), then the default store
  (`SecretStore.get()`, when there is a current project), then the process
  environment for any name still missing.

* **an inline Credential whose variables name a machine secret** (`secret_ref`) — the value key from the
  bound (or default) store, else the named machine secret. Never the row's
  config — a config is value-free.

* **`credential`** + **`vars`** — `{value key: env var}` of a named credential: from
  the bound store first, else where the deployment that answers the row keeps it. A
  setting that differs per machine (a webhook URL) is one of these, not config. A
  credential with several sign-in methods also hands over which one is set up here
  (`credentials.choice`) and, for a connection method, the grant's `token`. A Credential
  nobody declared yet (a source saved for Me) is read from the shipped one of that name.

* **`connection`** — the bound connection's provider, else the manifest's
  ([§6](#6-connections--the-same-pattern-for-accounts)).

No new auth shape: a data source's names are the same `ENV_VAR_NAME`s a
credential declares, so one store serves both.

### Two instances of one source

A data source row is an **instance**: a source type, its config, and its
bindings. Two Gmail accounts — or two Drives with different folders — are two rows,
and each keeps its own:

```python
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.secrets import SecretStore

work = await DataSource.get("work gmail")
home = await DataSource.get("home gmail")  # same source type, its own config
await work.set_secret_store(await SecretStore.get("vault", {"prefix": "gmail.work."}))
await home.set_secret_store(await SecretStore.get("vault", {"prefix": "gmail.home."}))
```

## 6. Connections — the same pattern, for accounts

A data source that acts as an account declares it in its manifest instead of
variable names — a `connection` dependency: what reading takes in `scopes`, and what only
writing back takes in `write_scopes`:

```json
{ "name": "gdrive", "dependencies": { "connection.google.drive": { "connection": {
    "provider": "google", "group": "drive",
    "scopes": ["https://www.googleapis.com/auth/drive.readonly"],
    "write_scopes": ["https://www.googleapis.com/auth/drive"] } } } }
```

`source.connections` is what THIS source needs: a source that writes back (the default) asks for both, a
`read_only` one only for reading.

```python
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.connections import Connection, MissingScopes, NotConnected

source = await DataSource.get("work drive")
providers = source.connections.names()  # ["google"] — the connections among its declared dependencies

try:
    google = await Connection.get("google")  # the held grant for this user
    await google.validate_scopes(source.connections.scopes("google"))
except NotConnected as e:
    google = await e.connection.connect()  # the unconnected row rides on the error; browser or device flow
except MissingScopes as e:
    google = await google.connect(reauthorize=True)  # e.missing names the scopes; consent runs again

await source.set_connection(google)

async with await source.open() as live:  # open() asks the bound connection for a token
    ...
```

`Connection.get` resolves a provider name the way `SecretStore.get()` takes a
default: there is one grant per provider per user, so the name is enough.
`validate_scopes` compares with the scopes the provider's grant is configured to
request — what a connect consents to: the provider's own, plus what a source on this machine
needs now (`core/setup/wanted_scopes.py`), so a connect made after a writing source exists asks for write access. `require(provider)` is the older name for
`Connection.get` and stays.

An external store is a consumer of both kinds — it acts as an account and holds
named values. The `gcp` secret manager asset ships one; another registers with `register_store`:

```python
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.connections import Connection
from flow_sdk.secrets import SecretStore

agentmail = await DataSource.get("agent mailbox")
remote = await SecretStore.get("gcp", {"project": "acme-prod", "prefix": "agentmail-production-"})

google = await Connection.get("google")  # remote.connections.names() → ["google"]
await google.validate_scopes(remote.connections.scopes("google"))
await remote.set_connection(google)  # the account comes from the connection, never from config

await remote.validate_keys(agentmail.credentials.names())
await agentmail.set_secret_store(remote)  # the agentmail source now loads its key from GCP
```

## 7. Set up a project — `flow project setup`

Everything above is one credential or one connection at a time. `flow project setup` does them all,
from the command line, for the project in the working directory:

```bash
flow credentials declare credential.json  # declare one in this folder's project (created if none)
flow project setup --dry-run    # what the project needs, and what already holds
flow project setup              # walk it: sign in, type keys, or leave one empty for AI Assist
flow project setup --no-ai      # never hand a value to AI Assist
flow credentials check telegram # exit 0 when every development value is present
flow credentials set telegram TELEGRAM_BOT_TOKEN=123456:abc  # store one (declares it from its template)
flow credentials set telegram --stdin  # the same, VAR=VALUE lines on stdin: how an agent stores one
flow connections test google --scope https://www.googleapis.com/auth/drive.readonly
```

A credential the project needs is declared with `flow credentials declare` (the manifest is a
`credential.json`: `name`, `vars`, `setup`, never a value; declaring it again updates it in place;
`needed_for` is the one line the setup dialog shows beside its name — what the project uses it for —
and `justification` the full reason behind the info icon),
or `credentialsService.save({scope: 'project', project_id, manifest})` from the TS SDK. After setup,
its status — `credentials_status(project)` in Python, `credentialsService.status(projectId)` in TS,
`GET compute_node/@local/credentials/status?project_id=` over REST — says `state: "connected"` and
each var `present`, `found_in: "env"`; it never carries a value.

It **collects** what the project's installed roots need — its data sources, agents, dependencies and
the credentials it authored itself (each requirement lists its `roots`; a driver or a template alone
needs nothing, and collecting declares nothing) — from the dependencies of every data source it holds
(`declared_dependencies`: its driver's `dependencies` and `permissions`, then its own) — a
`connection` entry is a connection, a `credential` entry a Credential (named, or written inline),
and a plain variable name maps to whichever credential (declared, else a shipped template) declares
it. A name nothing declares is reported, never guessed. It then **compiles** a wizard, held in
memory and never written, and runs it with the stock runner:

| requirement | steps (each `on_fail: continue`)                                                                  | check                                   |
| ----------- | ------------------------------------------------------------------------------------------------- | --------------------------------------- |
| connection  | `flow connections connect <provider> --group <g> --scope …` — consent is a person's click, so there is no AI rung | `flow connections test <p> --group <g> --scope …` |
| credential  | an `ask` per missing value (masked when `secret`, a file picker when `kind: "file"`), carrying the credential's `setup` as its guide and **AI Assist**; then `flow credentials set <name> --from-inputs` | `flow credentials check <name>`         |

Every `CredentialSpec` carries `setup`: how to obtain its values, written for a person and an
agent alike. Each question shows it as its guide, and **AI Assist** hands the question to the
`provisioner` agent, which follows it and answers the SAME question with
`flow ask answer <id> --stdin` (or `--file <path>`), producing the value inside the pipe — a value on
a command line is visible to every process on the box and lands in the agent's own transcript. The
step gets the same answer whoever gave it. Once the agent starts, the question waits the setup's own
span — `setup_timeout_seconds` on the credential, else 10 minutes — not a person's minute. Authoring
refuses a credential without `setup`; a pack written before it existed still loads, and setup
reports it as having no AI Assist. In the app it is a button beside the question; at a terminal,
leaving the question empty is how a person asks for it. Values travel ask → the run →
the environment of `flow credentials set`; nothing prints them, and the CLI log keeps names only.
Running it again is the resume: whatever holds is skipped. The environment is `development`.
`flow credentials delete <name>` removes a credential and its values from every store, and
`flow credentials audit` checks that nothing deleted is still stored anywhere
([secret_share](../secret_share.md#deleting--nothing-left-behind)).

## What each call replaced

| call                                                  | before                                                                                                   |
| ----------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| `SecretStore.get("env_file", …)`                      | `env_local_store.read_env_local_values`, `write_env_local`, `list_env_local` (gitignore guard kept)      |
| `SecretStore.get("vault", …)`                         | `credential_store._load_vault`, `cli.auth.secrets.write_secret`, `get_secrets`                           |
| `Credential.get(name, project=None)`              | `credential_resolver.credentials_in_scope(project)` filtered by hand                                     |
| `spec.secret_store(environment)`                      | `credential_store.location_name` + `Credential.store_for(env)` spread over read, write and forget    |
| `DataSource.get(name)`                                | `DataSource.get_all({"name": ...})`                                                                      |
| `source.set_secret_store` / `set_connection` + `open` | `resolve_credentials` reading `os.environ`, a named vault entry and `token_for(auth.connector)` directly |
| `Connection.get(provider)`                            | `flow_sdk.connections.require(provider)` (kept)                                                          |
| `connection.validate_scopes(scopes)`                  | comparing `Connection.scopes` by hand; a missing scope failed at the provider call                       |
| `connection.connect(reauthorize=True)`                | the Connections screen's Reconnect only                                                                  |
| `context.current_project()`                           | `Project.find_by_cwd` at each call site, exact folder only                                               |

Every guarantee carries over: values and tokens travel as `SecretStr`, only
names are ever logged (`MissingSecrets` carries variable names, `MissingScopes`
scope names), status never reads a value, and a value is never written to a file
git would commit.

## Still open

1. **Registry or rows.** `SecretStore.get(type, config)` needs no row for the two
   shipped types. A `SecretStore` row (with a name, owner and saved config) only
   when a configured external store with an account arrives — then `get` also
   accepts a saved store's name, and a binding can name it instead of a config.
2. **`os.environ`** **as a store.** A third, load-only type (`env_vars`, no config)
   for CI and cloud machines — then a machine with no env file binds that instead
   of relying on the unbound fallback.

