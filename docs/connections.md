---
id: 75e18207-6720-4712-b988-0618bb746433
title: Connections, credentials and scopes
tags:
- connections
- connections.connector
- connections.project
- connections.source
- connections.scopes
- connections.modules
description: How a person connects a provider, how projects declare connections, and
  how data sources ask for credentials and scopes.
version: 12
---
# Connections, credentials and scopes

> ```statements
> tag: connections.source
> depends_on:
>   - connections.connector
> statements:
>   - text: A message channel, like any other data source, may ask for credentials and scopes.
>     basis: stated
>     issues:
>       - 'A driver says it needs a connection two ways, auth.connector with permissions or auth.credential with an oauth way, and each is read by different code: requirements, Verify, the sign-in title and the Connect button read only auth.connector (flow_sdk/builtin/readiness.py:94, flow_sdk/builtin/data_source.py:2755).'
>       - On create a source declares its connection only when it has a project and only for auth.connector (_declare_connections, flow_sdk/builtin/data_source.py:1374); an auth.credential source declares nothing, so a Gmail source saved for Me never finds its Google sign-in and asks for an app password (flow_sdk/ingest/credentials.py:62).
>       - 'A source saved for Me has no setup: setup_action refuses with NO_SETUP_PROJECT (flow_sdk/builtin/data_source.py:1933).'
>       - A setup need (SetupNeedSpec) carries only text, so it cannot say which connection, group and scopes to connect.
>       - The scopes a source needs are computed three ways (DataSource.connections, requirements_of_source, wanted_scopes._scopes_of) and coverage is checked five ways, two of them without the group (flow_sdk/builtin/project_setup.py:956, flow_sdk/core/connections/specs.py:78).
>     about:
>       - flow_sdk/builtin/data_source.py
>       - flow_sdk/ingest/credentials.py
>       - flow_sdk/builtin/readiness.py
>       - flow_sdk/core/oauth/wanted_scopes.py
> requirements:
>   - text: A driver names one credential; a connector-only driver ships a credential whose single way is an oauth sign-in (provider, group, scopes from its permissions), replacing auth.connector.
>   - text: 'On create a source declares its credential in its own scope: its project when it has one, the user scope otherwise.'
>   - text: 'A source without a project runs its own setup: its credential ways, with Connect for a sign-in way, then Verify.'
>   - text: A setup need carries the connection reference (provider, group, scopes) so any screen can offer Connect.
>   - text: One function answers which scopes a source needs and one answers whether a grant covers them, both by group.
> ```
>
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

