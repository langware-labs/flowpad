---
id: 75e18207-6720-4712-b988-0618bb746433
title: Connections, credentials and scopes
tags:
- connections
- connections.connector
- connections.credential
- connections.declare
- connections.load
- connections.modules
description: How a person connects a provider, how projects declare connections, and
  how data sources ask for credentials and scopes.
version: 23
---
# Connections, credentials and scopes

> Statements by the owner. Do not edit without the owner's approval.

```statements
tag: connections.connector
statements:
  - text: A connector declares the scopes it supports, per group, in one place; everything else reads them from there.
    basis: stated
    issues:
      - 'A Google scope is written in five places: the Google console, the hub''s SCOPES, OPTIONAL_SCOPES and SCOPE_GROUPS (hub repository, flowpad/plugins/google/config.py), the desktop LocalOAuthProvider scopes and optional_scopes (flow_sdk/core/oauth/provider_registry.py), driver dependencies, and credential sign-in methods.'
      - 'The desktop registry declares no groups: LocalOAuthProvider has one flat scopes list, optional_scopes and a default_group name (flow_sdk/core/oauth/provider_registry.py), so a local connector cannot have groups; hub groups are read from the hub catalogue.'
      - tests/unit/test_connector_scopes_declared.py checks a scope against the desktop's flat list, never its group, and skips hub-only connectors; the per-group check exists only in the hub repository, only for Google, and not against the console.
      - The Google console's consent screen is set by hand and cannot read the manifest; it can only be checked against it.
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/core/oauth/hub_providers.py
  - text: 'One connector serves several services of a provider, each through its own scope group (the google connector: groups drive, gmail and calendar).'
    basis: stated
    issues:
      - The default (drive) group's token keeps the connector's own name (google_credentials, GOOGLE_OAUTH_USER_TOKEN) while every other group's is named after its group (group_credentials_name in flow_sdk/core/oauth/provider_registry.py), and a request that names no group gets the drive token.
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/core/oauth/hub_oauth.py
  - text: I can connect, and see, any connection whenever I want, including two accounts of the same provider.
    basis: stated
    issues:
      - 'The Connections screen can connect a group only from a row it already shows: the Add dialog offers providers without groups (ui/src/components/connections-manager.tsx), so a first Gmail or Calendar sign-in cannot start there, and no screen connect sends scopes.'
      - A group that is not connected is absent from the Connections screen, a group held without the default token shows no row (ui/src/components/connections-manager.tsx), and a local connector shows no account (flow_sdk/core/connections/specs.py).
      - A local connector (github, anthropic, microsoft) stores its token under user and credential name only (_sod_key, flow_sdk/request_context/methods.py), so a second account replaces the first.
      - 'The SDK Connection takes no account, and Connection.token() ignores the group: the token route returns the provider''s default token (flow_sdk/connections.py, flow_sdk/app/actions/oauth_action.py).'
    about:
      - ui/src/components/connections-manager.tsx
      - flow_sdk/cli/commands/connections_cmd.py
      - ts_sdk/src/react/hooks/useOAuthConnection.ts
      - flow_sdk/app/actions/oauth_action.py
  - text: 'Hub-managed OAuth: the connection is saved at the hub and handed to the client by redirect. The desktop may also have local OAuth, which it signs in, keeps and refreshes itself.'
    basis: stated
    about:
      - flow_sdk/core/oauth/hub_oauth.py
      - flow_sdk/core/oauth/provider_registry.py
  - text: Connections never touch the Auth0 login.
    basis: stated
    about:
      - flow_sdk/core/oauth/provider_registry.py
requirements:
  - text: The Connections screen starts a first sign-in for any group and can pass scopes; the SDK Connection takes an account and its token() honours group and account; a Credential's sign-in method sends its declared scopes.
  - text: The Connections screen shows a group's row whether or not the default group is held, and local connectors show their account.
  - text: Google's scopes leave the desktop registry and a source's scopes are bounded by the hub catalogue's group; the hub declares them once; LocalOAuthProvider gets groups.
  - text: The desktop test checks each declared scope against its named group, for every connector; outlook, teams and github_pr name a group.
  - text: Local connectors, and hub connectors with no account probe, key a connection by provider, group and account.
```

```statements
tag: connections.credential
depends_on:
  - connections.connector
statements:
  - text: 'A Credential defines each variable''s name and how to obtain it: typed by the person, or filled through a connector''s login with the scopes it needs. A driver only recommends the names; the actual Credential may choose others.'
    basis: stated
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
      - flow_sdk/schema/data_spec/data_driver_spec.py
      - ui/src/components/credentials-view/CredentialView.tsx
  - text: A connection sign-in fills a named variable, like a typed value does.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
      - ui/src/components/credentials-view/CredentialView.tsx
  - text: A Credential may offer several sign-in methods, one marked as recommended; setup picks one, and only its variables are filled.
    basis: stated
    issues:
      - satisfied_method answers for status and flow credentials load, but _expand_methods (flow_sdk/schema/data_spec/credential_spec.py) still turns methods into ONE_OF variables with a way, and readiness, setup and the data-source read decide from that view.
      - The per-variable view is read separately in flow_sdk/ingest/credentials.py (_way), flow_sdk/builtin/readiness.py (active_way), flow_sdk/builtin/project_setup.py (group_held) and ts_sdk/src/entities/credential.ts (groupSatisfied).
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
      - flow_sdk/schema/data_spec/credential_status_spec.py
      - flow_sdk/ingest/credentials.py
  - text: A Credential never holds a value.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
  - text: A Credential is its own asset, or is declared inside another spec.
    basis: stated
    issues:
      - An inline Credential is read only as variable names (flow_sdk/ingest/credentials.py, flow_sdk/builtin/source_requirements.py); its sign-in methods are never consulted.
    about:
      - flow_sdk/schema/data_spec/dependency_spec.py
      - flow_sdk/ingest/credentials.py
requirements:
  - text: ONE_OF, the variable's way and the Credential's ways are gone from the in-memory, status and TS shapes; MUST and OPTIONAL are the only requirement marks.
  - text: Readiness, setup, the data-source read and the TS helpers use satisfied_method.
  - text: A refused file's error names the fields to use; schema 2 files and the ways field are no longer read.
  - text: An inline Credential works like an asset one, sign-in methods included.
```

```statements
tag: connections.declare
depends_on:
  - connections.connector
  - connections.credential
statements:
  - text: A project, an agent, a data source or its driver may declare Credentials; a message channel is like any other data source.
    basis: stated
    issues:
      - Verify and the first-need title read only a connection dependency (_verify_connection and needs, flow_sdk/builtin/data_source.py), so a Credential's connection sign-in method is not checked by Verify's connection probe.
      - 'A source signs in with one entry only: its driver''s first, or its own of the same name (sign_in_of, flow_sdk/dependencies/declared.py).'
    about:
      - flow_sdk/builtin/data_source.py
      - flow_sdk/schema/data_spec/data_driver_spec.py
      - flow_sdk/builtin/readiness.py
      - flow_sdk/dependencies/declared.py
  - text: A source may declare the type of connection it needs (for example gmail); it does not care which one it gets or how it was obtained.
    basis: stated
    issues:
      - The gmail driver names its own Credential, not the type of connection it needs (data_driver/gmail/data_driver.json).
    about:
      - flow_sdk/schema/data_spec/connection_need_spec.py
      - flow_sdk/ingest/credentials.py
  - text: When more than one connection matches, the person picks one in setup; a single match is used as it is.
    basis: stated
    issues:
      - Project setup's connection row names no account; which account is asked per source, in the source's own setup (_which_account, flow_sdk/builtin/data_source.py).
    about:
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/request_context/methods.py
  - text: A Credential declared for Me is saved in the user's profile, in the user's Flowpad home folder.
    basis: stated
    issues:
      - declare_credential and flow credentials declare write only into a project (flow_sdk/builtin/credential_service.py, flow_sdk/cli/commands/credentials_cmd.py).
    about:
      - flow_sdk/builtin/data_source.py
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/ingest/credentials.py
  - text: A project's Credentials are its own plus those its sources and agents need; setup lists them all.
    basis: stated
    about:
      - flow_sdk/builtin/project_setup.py
  - text: 'Setup lists every declared Credential; an optional one is a suggestion. The skip rules stay as they are: the person may skip any item, a required one too.'
    basis: stated
    issues:
      - The connection node and op are keyed by provider alone (flow_sdk/core/setup/derive.py, flow_sdk/builtin/project_setup.py), so two groups of one provider share one node.
      - The setup tree leaves out anything not required (flow_sdk/core/setup/derive.py), so a setup run never sets up an optional item; only the list row's own button does.
      - Verify's needs drop the group and the missing scopes (connection_need in flow_sdk/builtin/source_needs.py, _missing_grant in flow_sdk/builtin/data_source.py).
    about:
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/core/setup/derive.py
  - text: Connect reuses a connection of the same account that already covers the needed scopes, extra ones included.
    basis: stated
    about:
      - flow_sdk/app/actions/oauth_action.py
  - text: Any connection or Credential error offers the same reconnect; an old connection moves to the current form when it is reconnected.
    basis: stated
    issues:
      - Drivers' Verify still answers its own sentence instead of the typed error (gdrive, gcs, github_pr, slack and teams source.py), and readiness and the CLI give a text fix.
      - No Reconnect is offered from a readiness item, the CLI or project setup; the shared Connect never sends the need's missing scopes (ui/src/components/oauth/use-provider-sign-in.ts).
    about:
      - flow_sdk/builtin/readiness.py
      - flow_sdk/builtin/data_source.py
      - ui/src/components/connections-manager.tsx
requirements:
  - text: A driver that reads through a connection declares the connection type, not a Credential wrapping it (gmail).
  - text: A Me source whose driver names a Credential offers every sign-in method of that Credential in its own setup, not only the connection one.
  - text: Verify's needs carry the group and the missing scopes, and Connect sends those scopes.
  - text: The connection node and op are keyed by provider and group.
  - text: A Credential dependency marked optional is shown as a suggestion.
  - text: The optional mark of a Credential entry is kept, inline ones included.
  - text: Drivers' Verify, readiness, the CLI and project setup use the typed error and offer the same Reconnect.
  - text: Reconnect saves the connection in the current form and removes the old one; a connection in an old form is reported as needing a reconnect.
```

```statements
tag: connections.load
depends_on:
  - connections.credential
  - connections.declare
statements:
  - text: A project's Credentials are loaded into the environment by default when its agent or code starts.
    basis: stated
    issues:
      - At start a process is handed only stored variables (flow_sdk/builtin/credential_resolver.py); a connection's token comes only on request, through load.
      - A web app started by the flow app CLI gets no Credentials (start_detached, flow_sdk/core/dev_server.py); web apps and compute ops the backend starts get the project's own stored variables only, no Me-scope values.
    about:
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/core/dev_server.py
      - flow_sdk/core/compute/exec.py
  - text: When a variable or a Credential is needed and not there, the agent or code calls load for it directly, by variable name or by Credential; load puts it in the environment, or says what is missing and how to get it.
    basis: stated
    issues:
      - flow credentials load reports what is there and what is missing but puts nothing in the agent's environment; values still reach one command at a time through flow secrets run.
    about:
      - flow_sdk/cli/commands/secrets_cmd.py
      - flow_sdk/secrets/active.py
  - text: Variable names are unique where they are loaded; setup detects a conflict when the second one is added and asks for another name.
    basis: stated
    issues:
      - A second Credential with the same variable in one scope is refused on save (_clash_in_scope, flow_sdk/builtin/credential_service.py) and no other name is offered.
      - The same variable in a Credential of Me and one of the project is noted in setup's list but not checked on save, and the project's still wins on read.
    about:
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/builtin/credential_service.py
  - text: A source that declares only a type of connection gets its token directly, with no variable name.
    basis: stated
    about:
      - flow_sdk/ingest/credentials.py
requirements:
  - text: The per-call map is keyed by variable name, and a connection's token travels under its variable name.
  - text: A web app started by the flow app CLI gets the project's Credentials.
  - text: A running agent reads a value for one command with flow secrets run, by variable name or by Credential; nothing is written to its environment.
  - text: Setup asks for another name at the moment the second Credential is added.
```

```statements
tag: connections.modules
depends_on:
  - connections.connector
  - connections.credential
  - connections.declare
  - connections.load
statements:
  - text: Connector, Credential, declaration and load are modular, cleanly separated code components.
    basis: stated
    about:
      - flow_sdk/core/oauth
      - flow_sdk/builtin/credential_service.py
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/builtin/data_source.py
  - text: One function answers which scopes a source needs, and one answers whether a grant covers them, both by group.
    basis: stated
    issues:
      - 'Coverage is answered in four places: coverage (flow_sdk/core/connections/specs.py), missing_granted (flow_sdk/core/oauth/provider_registry.py), an inline copy in DataSource._missing_grant (flow_sdk/builtin/data_source.py) and an inline check in connect (flow_sdk/core/connections/orchestrator.py).'
      - 'Three callers pick needed scopes their own way: DataSource.connections (flow_sdk/builtin/data_source.py), requirements_of_source (flow_sdk/builtin/source_requirements.py) and _scopes_of (flow_sdk/core/setup/wanted_scopes.py).'
      - The scopes of a Credential's connection sign-in method are in none of them; they are checked separately in oauth_states (flow_sdk/builtin/credential_status.py).
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/connections.py
      - flow_sdk/builtin/readiness.py
requirements:
  - text: 'Each component owns its job once: the connector component answers coverage, the Credential component declares, load obtains values, and a data source only states its need.'
```
