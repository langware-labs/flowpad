---
id: 75e18207-6720-4712-b988-0618bb746433
title: Connections, credentials and scopes
tags:
- connections
- connections.connector
- connections.project
- connections.source
- connections.credential
- connections.scopes
- connections.modules
description: How a person connects a provider, how projects declare connections, and
  how data sources ask for credentials and scopes.
version: 23
---
# Connections, credentials and scopes

> Statements by the owner. Do not edit without the owner's approval.

```statements
tag: connections.project
depends_on:
  - connections.connector
statements:
  - text: A project may optionally declare the OAuth connection it needs; setup suggests it.
    basis: stated
    issues:
      - is_derived (flow_sdk/builtin/project_setup.py:371) treats every oauth credential as installed for a need, so one the project authored is listed only while a source or agent also needs it.
      - A kind oauth credential has no group (flow_sdk/schema/data_spec/credential_spec.py), so a project cannot declare a Gmail connection apart from Drive.
      - Setup keys a connection by provider alone (connection:{provider}, flow_sdk/core/setup/derive.py:429), and its step runs flow connections connect with no group or scopes (flow_sdk/builtin/project_setup.py:561).
      - Setup drops any requirement that is not required (flow_sdk/core/setup/derive.py:142), so an optional connection is never suggested.
    about:
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/schema/data_spec/credential_spec.py
      - flow_sdk/core/setup/derive.py
requirements:
  - text: A kind oauth credential carries a group, and one the project authored (derived false) is its own root in setup.
  - text: Setup keys a connection by provider and group and connects with both and the declared scopes.
  - text: Setup lists an optional declared connection as a suggestion that can be skipped.
```

```statements
tag: connections.source
depends_on:
  - connections.connector
statements:
  - text: A message channel, like any other data source, may ask for credentials and scopes.
    basis: stated
    issues:
      - 'A driver says it needs a connection two ways, auth.connector with permissions or auth.credential with an oauth way, and each is read by different code: requirements, Verify, the sign-in title and the Connect button read only auth.connector (flow_sdk/builtin/readiness.py:94, flow_sdk/builtin/data_source.py:2755).'
      - On create a source declares its connection only when it has a project and only for auth.connector (_declare_connections, flow_sdk/builtin/data_source.py:1374); an auth.credential source declares nothing, so a Gmail source saved for Me never finds its Google sign-in and asks for an app password (flow_sdk/ingest/credentials.py:62).
      - 'A source saved for Me has no setup: setup_action refuses with NO_SETUP_PROJECT (flow_sdk/builtin/data_source.py:1933).'
      - A setup need (SetupNeedSpec) carries only text, so it cannot say which connection, group and scopes to connect.
      - The scopes a source needs are computed three ways (DataSource.connections, requirements_of_source, wanted_scopes._scopes_of) and coverage is checked five ways, two of them without the group (flow_sdk/builtin/project_setup.py:956, flow_sdk/core/connections/specs.py:78).
    about:
      - flow_sdk/builtin/data_source.py
      - flow_sdk/ingest/credentials.py
      - flow_sdk/builtin/readiness.py
      - flow_sdk/core/oauth/wanted_scopes.py
  - text: A data source may declare its own Credentials, and its driver may declare Credentials.
    basis: stated
    issues:
      - Only the driver declares, and only one (AuthSpec.credential, flow_sdk/schema/data_spec/data_driver_spec.py:108); a data source cannot add its own.
      - Flowpad asks for a source's Credential only through a project's setup, so a source saved for Me is never asked and a Gmail source falls back to the app password (setup_action refuses with NO_SETUP_PROJECT, flow_sdk/builtin/data_source.py:1933).
  - text: A Credential spec may be declared inside another entity's spec, as a sub-spec, as well as on its own as a Credential asset.
    basis: stated
    issues:
      - A Credential exists only as an asset folder (agentic-assets/credential/<name>/credential.json); a driver names it and cannot declare one inline.
  - text: 'A data source or its driver may declare a dependency on a connection: "I need Gmail", whichever account.'
    basis: stated
    issues:
      - A driver's auth also accepts env or secrets beside credential and connector, and only one of them at a time (flow_sdk/schema/data_spec/data_driver_spec.py:108).
  - text: A Credential never holds a value; the values are stored where the source runs.
    basis: stated
  - text: A Credential may offer several sign-in methods; any one satisfied is enough.
    basis: stated
    issues:
      - The code calls a sign-in method a way (CredentialVarSpec.way, CredentialSpec.ways in flow_sdk/schema/data_spec/credential_spec.py).
  - text: A driver's Credential may declare several sign-in methods and mark one as recommended; setup offers the recommended one first.
    basis: stated
    issues:
      - A Credential has no recommended mark; the order of its ways is the order of its variables.
  - text: A sign-in method is either values the person gives (an app password, a token) or a connection with its provider, group and scopes.
    basis: stated
    issues:
      - A connection is written as a variable of kind oauth that holds no value (GMAIL_SIGNIN in the gmail credential), and its Connect button is disabled (ui/src/components/credentials-view/CredentialView.tsx).
requirements:
  - text: A driver names one credential; a connector-only driver ships a credential whose single way is an oauth sign-in (provider, group, scopes from its permissions), replacing auth.connector.
  - text: 'On create a source declares its credential in its own scope: its project when it has one, the user scope otherwise.'
  - text: 'A source without a project runs its own setup: its credential ways, with Connect for a sign-in way, then Verify.'
  - text: A setup need carries the connection reference (provider, group, scopes) so any screen can offer Connect.
  - text: One function answers which scopes a source needs and one answers whether a grant covers them, both by group.
```

```statements
tag: connections.credential
depends_on:
  - connections.source
  - connections.connector
statements:
  - text: 'A Credential variable is something the person enters directly as input or indirectly as oauth login: an address, a password, a token.'
    basis: stated
  - text: Every variable is uniquely identified by its var name.
    basis: stated
  - text: A Credential defines its variables; a connector may fill one.
    basis: stated
  - text: A Credential with no sign-in methods is satisfied by its MUST variables; MUST and OPTIONAL are the only requirement marks.
    basis: proposed
    issues:
      - A third mark, ONE_OF, groups variables into alternatives (CredentialVarSpec.required, flow_sdk/schema/data_spec/credential_spec.py:59).
  - text: A Credential's sign-in methods are listed by the Credential itself, each with its own label.
    basis: proposed
    issues:
      - A method is rebuilt from variables tagged with a way name (CredentialVarSpec.way, ways() in flow_sdk/schema/data_spec/credential_status_spec.py).
  - text: 'A sign-in method supplies Credential variables: the person types them in, or a connector fills them through a login.'
    basis: proposed
  - text: One function answers which sign-in method of a Credential is satisfied, and runtime, setup, readiness and the credential view all use it.
    basis: proposed
    issues:
      - Ways are read separately in flow_sdk/ingest/credentials.py, flow_sdk/builtin/credential_status.py, flow_sdk/builtin/project_setup.py and ts_sdk/src/entities/credential.ts.
  - text: The credential view shows one card per sign-in method, and a connection method has a working Connect button.
    basis: proposed
    issues:
      - The sign-in variable's Connect button is disabled (ui/src/components/credentials-view/CredentialView.tsx).
  - text: A Credential has one shape; a file in any other shape is refused with an error naming the fields to use.
    basis: proposed
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
      - flow_sdk/schema/data_spec/credential_status_spec.py
      - flow_sdk/ingest/credentials.py
      - ui/src/components/credentials-view/CredentialView.tsx
```

```statements
tag: connections.connector
statements:
  - text: I can connect Gmail, and any other connection, whenever I want.
    basis: stated
    issues:
      - The Connections screen connect (useOAuthConnection.connect) sends only reauthorize, never a scope group, so Google from that screen always connects Drive.
      - flow connections connect sends no group and no scopes (flow_sdk/cli/commands/connections_cmd.py:115).
      - The Connections list has one row per provider showing the default token only (flow_sdk/core/connections/specs.py:51), so a Gmail grant never appears.
      - A credential's oauth sign-in variable shows no Connect button (ui/src/components/credentials-view/CredentialView.tsx disables it).
    about:
      - ui/src/components/connections-manager.tsx
      - flow_sdk/cli/commands/connections_cmd.py
      - ts_sdk/src/react/hooks/useOAuthConnection.ts
  - text: The Flowpad hub holds the Gmail connection, just like it holds the Drive connection.
    basis: stated
    issues:
      - 'The hub side holds it (staging hub v0.29.919 ships the gmail scope group), but the desktop reaches the gmail group only through a source''s project setup: the Connections screen, the CLI and the SDK never ask for it.'
    about:
      - flow_sdk/core/oauth/hub_oauth.py
      - flow_sdk/app/actions/oauth_action.py
  - text: 'A connection is not a secret: its token lives in the hub''s connection store, and a Credential only points to it.'
    basis: stated
    issues:
      - A connection sign-in method is written as a credential variable (GMAIL_SIGNIN, kind oauth), as if it held a value (flow_sdk/schema/data_spec/credential_spec.py).
  - text: I can connect two accounts of the same provider at once.
    basis: stated
    issues:
      - Tokens are keyed by user and credential name only (flow_sdk/request_context/methods.py:291), so a second account replaces the first.
  - text: Connections never touch the Auth0 login.
    basis: stated
    about:
      - flow_sdk/core/oauth/provider_registry.py
  - text: Google Drive, Google Calendar and Gmail are the same connector with different scopes.
    basis: stated
    issues:
      - The hub names the connector googledrive (flowpad/plugins/googledrive in the hub repository) and the desktop aliases it through hub_name in flow_sdk/core/oauth/provider_registry.py.
      - 'Drive is the implicit default group: its token is the connector''s own name (google_credentials, GOOGLEDRIVE_OAUTH_USER_TOKEN) and only Gmail and Calendar get group names (group_credentials_name in flow_sdk/core/oauth/provider_registry.py).'
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/core/oauth/hub_oauth.py
requirements:
  - text: Rename the hub connector googledrive to google, keeping the googledrive callback, token names and routes as aliases for older desktops.
  - text: 'Connect takes provider, group and scopes from every surface: the Connections screen, the CLI (--group, --scope), the SDK Connection.connect and a credential''s sign-in way.'
  - text: The Connections list shows one row per provider and group with its granted scopes.
```

```statements
tag: connections.scopes
depends_on:
  - connections.connector
statements:
  - text: A connector declares the scopes it supports.
    basis: stated
    issues:
      - 'A connector''s scopes are written in five places with nothing checking they agree: the Google console, the hub''s SCOPE_GROUPS (hub repository), the desktop LocalOAuthProvider scopes and optional_scopes (flow_sdk/core/oauth/provider_registry.py:310), driver permissions and credential oauth variables; tests/unit/test_connector_scopes_declared.py now checks the desktop side only.'
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/core/oauth/hub_providers.py
  - text: A data source declares the connection and the scopes it requires.
    basis: stated
    issues:
      - A driver declares it two ways, auth.connector with permissions or a credential's oauth way (flow_sdk/schema/data_spec/data_driver_spec.py:108), and requirements_of_source reads only the first (flow_sdk/builtin/readiness.py:94).
    about:
      - flow_sdk/schema/data_spec/data_driver_spec.py
      - flow_sdk/builtin/readiness.py
  - text: A connection is reused when it matches.
    basis: stated
    issues:
      - Reuse is tried only when no extra scopes are needed (flow_sdk/app/actions/oauth_action.py:429); a grant that already covers the extra scopes still asks for consent again.
      - 'A match ignores the account: tokens are keyed by user and credential name only (flow_sdk/request_context/methods.py:291), so a second Gmail account reuses and then overwrites the first.'
    about:
      - flow_sdk/app/actions/oauth_action.py
      - flow_sdk/core/oauth/provider_registry.py
requirements:
  - text: Each connector's scopes are declared once per group and a test checks every driver and credential against them, the hub catalogue included.
  - text: Connect reuses a held grant whenever it already covers the requested scopes, extra ones included.
  - text: A connection is keyed by provider, group and account, so two accounts of one provider live side by side.
```

```statements
tag: connections.modules
depends_on:
  - connections.connector
  - connections.scopes
  - connections.project
  - connections.source
statements:
  - text: Connections, project declarations and data source credentials are modular, cleanly separated code components.
    basis: stated
    issues:
      - 'The same jobs are done inside several components: grant coverage is checked in five places (flow_sdk/core/oauth/provider_registry.py:1101, flow_sdk/builtin/project_setup.py:956, flow_sdk/core/connections/specs.py:85, flow_sdk/connections.py:189, flow_sdk/builtin/credential_status.py:261) and the scopes a source needs are computed in three (flow_sdk/builtin/data_source.py:517, flow_sdk/builtin/readiness.py:79, flow_sdk/core/oauth/wanted_scopes.py:62).'
      - Data source code declares credentials itself (_declare_connections, flow_sdk/builtin/data_source.py:1374) instead of through the credential component's one declare path.
    about:
      - flow_sdk/core/oauth
      - flow_sdk/builtin/credential_service.py
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/builtin/data_source.py
requirements:
  - text: 'Each component owns its job once: the connection component answers coverage, the credential component declares, the data source component only states its need.'
```

