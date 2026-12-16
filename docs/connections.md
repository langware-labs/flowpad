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
      - 'A connector''s scopes are written in five places: the Google console, the hub''s SCOPE_GROUPS (hub repository), the desktop LocalOAuthProvider scopes and optional_scopes (flow_sdk/core/oauth/provider_registry.py:280), driver dependencies and permissions, and credential sign-in methods.'
      - 'The desktop has no scope groups: one flat list plus optional scopes (flow_sdk/core/oauth/provider_registry.py:280), while the hub declares groups.'
      - tests/unit/test_connector_scopes_declared.py checks only that a scope is in the desktop's flat list, not in its group, skips the hub, the console and hub-only connectors, and reads only auth.connector, so the drivers that declare dependencies (gdrive, gcs, outlook, teams, github_pr) are not checked.
      - The Google console's consent screen is set by hand and cannot read the manifest; it can only be checked against it.
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/core/oauth/hub_providers.py
  - text: 'One connector serves several services of a provider, each through its own scope group (the google connector: groups drive, gmail and calendar).'
    basis: stated
    issues:
      - The hub names the google connector googledrive, after one of its groups (flowpad/plugins/googledrive in the hub repository), and the desktop maps google to it through hub_name (flow_sdk/core/oauth/provider_registry.py:312).
      - The drive group's token keeps the connector's own name (google_credentials, GOOGLEDRIVE_OAUTH_USER_TOKEN) while every other group's is named after its group (google_gmail_credentials, group_credentials_name in flow_sdk/core/oauth/provider_registry.py:779), and a request that names no group gets the drive token (SCOPE_GROUPS in the hub's googledrive plugin config.py).
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/core/oauth/hub_oauth.py
  - text: I can connect, and see, any connection whenever I want, including two accounts of the same provider.
    basis: stated
    issues:
      - The Connections screen connect (useOAuthConnection.connect) sends only reauthorize, never a scope group, so the google connector from that screen always connects its drive group.
      - flow connections connect sends no group and no scopes (flow_sdk/cli/commands/connections_cmd.py:115); the SDK Connection.connect sends scopes but no group (flow_sdk/connections.py:198).
      - The Connections list has one row per provider showing the default token only (flow_sdk/core/connections/specs.py:51), so a gmail group grant never appears, and shows no account (identity is empty), so two accounts of one provider cannot be told apart.
      - A credential's oauth sign-in variable shows no Connect button (ui/src/components/credentials-view/CredentialView.tsx disables it).
      - The gmail group can be asked for only from a source's setup or a question card; the Connections screen, the CLI and the SDK never do.
      - Tokens are keyed by user and credential name only (_sod_key, flow_sdk/request_context/methods.py:287), so a second account replaces the first.
      - Disconnect takes no group (disconnect_oauth_provider, flow_sdk/app/actions/oauth_attachment.py:208), so one group's connection cannot be disconnected by itself.
      - flow connections test --scope checks the provider's default token, whatever the group (flow_sdk/cli/commands/connections_cmd.py:162).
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
  - text: Rename the hub connector googledrive to google everywhere (name, callback, token names, routes), with no alias for the old name; existing connections move over when they are reconnected.
  - text: 'Connect, test and disconnect take provider and group, and connect takes scopes, from every surface: the Connections screen, the CLI (--group, --scope), the SDK and a Credential''s connection sign-in method.'
  - text: The Connections list shows one row per provider, group and account with its granted scopes.
  - text: A hub-managed connector declares its groups and scopes once, in the hub's connector manifest, and the desktop reads them from the hub catalogue; a local one declares them once, on the desktop.
  - text: A driver or Credential names a group and only the scopes it needs, and a test checks they are within that group.
  - text: A connection is keyed by provider, group and account, so two accounts of one provider live side by side.
```

```statements
tag: connections.credential
depends_on:
  - connections.connector
statements:
  - text: 'A Credential defines each variable''s name and how to obtain it: typed by the person, or filled through a connector''s login with the scopes it needs. A driver only recommends the names; the actual Credential may choose others.'
    basis: stated
    issues:
      - 'A connection is declared two ways: a Credential of kind oauth, which has no group, or a connection sign-in method, which has one (signin_methods, flow_sdk/schema/data_spec/credential_spec.py); with the first a project cannot declare the google connector''s gmail group apart from its drive group.'
      - The names a driver reads are fixed in its own dependencies (vars, flow_sdk/schema/data_spec/dependency_spec.py); one data source cannot map them to other names.
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
      - flow_sdk/schema/data_spec/data_driver_spec.py
      - ui/src/components/credentials-view/CredentialView.tsx
  - text: A connection sign-in fills a named variable, like a typed value does.
    basis: stated
    issues:
      - 'A connection sign-in method cannot name its variable: the name is computed (GMAIL_SIGNIN, _signin_var in flow_sdk/schema/data_spec/credential_spec.py) and the variable never gets a value.'
      - Its Connect button is disabled (ui/src/components/credentials-view/CredentialView.tsx:217).
    about:
      - flow_sdk/schema/data_spec/credential_spec.py
      - ui/src/components/credentials-view/CredentialView.tsx
  - text: A Credential may offer several sign-in methods, one marked as recommended; setup picks one, and only its variables are filled.
    basis: stated
    issues:
      - Files list signin_methods with a recommended one, but every reader still uses the older per-variable view computed from them (way and ONE_OF, _expand_methods in flow_sdk/schema/data_spec/credential_spec.py).
      - That view is read separately in flow_sdk/ingest/credentials.py, flow_sdk/builtin/credential_status.py, flow_sdk/builtin/project_setup.py and ts_sdk/src/entities/credential.ts.
      - A file in the older shape is still read instead of refused (_methods_of_ways in flow_sdk/schema/data_spec/credential_spec.py).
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
      - A Credential can be declared inline in dependencies, but an inline one is read only as variable names; its sign-in methods are ignored (flow_sdk/ingest/credentials.py).
    about:
      - flow_sdk/schema/data_spec/dependency_spec.py
      - flow_sdk/ingest/credentials.py
requirements:
  - text: A Credential lists its sign-in methods itself, each with its own label; MUST and OPTIONAL are the only requirement marks.
  - text: One function answers which sign-in method is satisfied, and load, setup, readiness and the credential view all use it.
  - text: The credential view shows one card per sign-in method, and a connection method has a working Connect button.
  - text: A Credential has one shape; a file in any other shape is refused with an error naming the fields to use.
  - text: A connection sign-in method names the variable it fills.
  - text: A data source can give a variable another name than its driver recommends.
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
      - 'A Credential''s connection sign-in method is never a connection need: requirements read a Credential only as a Credential (flow_sdk/builtin/readiness.py:124), and Verify, the sign-in title and Set up read only auth.connector (flow_sdk/builtin/data_source.py:2940, :3108, :2130).'
      - 'Only a driver''s first dependency reaches its sources: of_driver reads the auth computed from it (flow_sdk/dependencies/declared.py:78), and any other is dropped.'
      - 'dependencies declared by a project or an agent are accepted and then ignored: the project''s list skips every entry without a location (flow_sdk/schema/data_spec/flow_json_spec.py:226), and an agent reads only requirements (flow_sdk/builtin/readiness.py:205).'
      - A data source's own declared Credential is seen by readiness but not used to sign in (flow_sdk/ingest/credentials.py).
      - A driver's older auth (connector, env, secrets) is still accepted beside dependencies, and google_calendar still ships it (flow_sdk/schema/data_spec/data_driver_spec.py).
    about:
      - flow_sdk/builtin/data_source.py
      - flow_sdk/schema/data_spec/data_driver_spec.py
      - flow_sdk/builtin/readiness.py
      - flow_sdk/dependencies/declared.py
  - text: A source may declare the type of connection it needs (for example gmail); it does not care which one it gets or how it was obtained.
    basis: stated
    issues:
      - The gmail driver names its own Credential, not the type of connection it needs, so a held gmail connection is found only through that Credential (flow_sdk/ingest/credentials.py).
    about:
      - flow_sdk/schema/data_spec/connection_need_spec.py
      - flow_sdk/ingest/credentials.py
  - text: When more than one connection matches, the person picks one in setup; a single match is used as it is.
    basis: stated
    issues:
      - 'There is nothing to pick from: only one connection is held per provider and group (_sod_key, flow_sdk/request_context/methods.py:287), and setup offers no choice (flow_sdk/builtin/project_setup.py:769).'
    about:
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/request_context/methods.py
  - text: A Credential declared for Me is saved in the user's profile, in the user's Flowpad home folder.
    basis: stated
    issues:
      - On create a source declares its connection only when it has a project and only for auth.connector (_declare_connections, flow_sdk/builtin/data_source.py:1446); a source of the gmail driver saved for Me declares nothing, so it never finds its google sign-in and asks for an app password (flow_sdk/ingest/credentials.py:78).
      - A Credential found at run time is looked up only among declared ones (credentials_in_scope, flow_sdk/builtin/credential_resolver.py); the shipped template is not one, so a Me source has no sign-in methods and its Google grant is never checked.
      - The functions that declare a Credential write only into a project (declare_credential and declare_oauth, flow_sdk/builtin/credential_service.py:572, :524).
    about:
      - flow_sdk/builtin/data_source.py
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/ingest/credentials.py
  - text: A project's Credentials are its own plus those its sources and agents need; setup lists them all.
    basis: stated
    issues:
      - is_derived (flow_sdk/builtin/project_setup.py:506) counts every oauth Credential as added for a source, so one the project declared itself is listed only while a source or agent also needs it.
      - When an item is removed with "Skip, always", _drop_orphans (flow_sdk/builtin/project_setup.py:1683) deletes such a Credential, values included, if no source or agent needs it.
    about:
      - flow_sdk/builtin/project_setup.py
  - text: 'Setup lists every declared Credential; an optional one is a suggestion. The skip rules stay as they are: the person may skip any item, a required one too.'
    basis: stated
    issues:
      - Setup builds a connection step of its own, one per provider (connection:{provider}, flow_sdk/core/setup/derive.py:536), instead of setting up the Credential's connection sign-in method; that step runs flow connections connect with no group or scopes (flow_sdk/builtin/project_setup.py:769).
      - Setup drops any requirement that is not required (flow_sdk/core/setup/derive.py:153), so an optional connection is never suggested.
      - 'A source saved for Me whose driver names a Credential, such as gmail, has no setup: setup_action refuses with NO_SETUP_PROJECT (flow_sdk/builtin/data_source.py:2105).'
      - A setup need (SetupNeedSpec, flow_sdk/schema/data_spec/setup_stage_spec.py) carries the provider but no group or scopes, so it cannot say which part of the provider to connect.
      - 'An optional connection is already required before setup sees it: of_driver drops a driver''s optional mark (flow_sdk/dependencies/declared.py:78) and collecting the needs ignores it (flow_sdk/builtin/project_setup.py:230).'
    about:
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/core/setup/derive.py
  - text: Connect reuses a connection of the same account that already covers the needed scopes, extra ones included.
    basis: stated
    issues:
      - Reuse is tried only when no extra scopes are needed (flow_sdk/app/actions/oauth_action.py:429); a grant that already covers the extra scopes still asks for consent again.
    about:
      - flow_sdk/app/actions/oauth_action.py
  - text: Any connection or Credential error offers the same reconnect; an old connection moves to the current form when it is reconnected.
    basis: stated
    issues:
      - 'There is no shared reconnect: each driver writes its own sentence telling the person what to do (flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver/gdrive/source.py:777, gcs/source.py:271, github_pr/source.py:96, slack/source.py:682), and readiness gives a text fix (flow_sdk/builtin/readiness.py:392).'
      - The Reconnect button exists only on the Connections screen (ui/src/components/connections-manager.tsx:942, :970), and it reconnects the provider without the group.
    about:
      - flow_sdk/builtin/readiness.py
      - flow_sdk/builtin/data_source.py
      - ui/src/components/connections-manager.tsx
requirements:
  - text: A need is a Credential or a type of connection; env and secrets on a driver become Credentials, inline or as assets.
  - text: 'On create a source declares its Credentials in its own scope: its project when it has one, the user scope otherwise.'
  - text: 'A source without a project runs its own setup: its sign-in methods, with Connect for a connection, then Verify.'
  - text: A setup need carries the connection reference (provider, group, scopes) so any screen can offer Connect.
  - text: Setup sets up each Credential and each connection need; a connection connects with its provider, group and scopes, and when several match setup asks which one to use.
  - text: Setup shows an optional declared Credential as a suggestion instead of dropping it, with the same skip as every other item.
  - text: 'Everything a project, an agent, a data source or its driver declares is read: every entry, with its optional mark.'
  - text: A Credential the project declared itself is listed in setup and never deleted as left over.
  - text: Connect skips the consent when the held connection already covers every scope asked, extra ones included.
  - text: A connection or Credential error is one typed error that says what to reconnect (the provider, group and scopes, or the Credential), and every screen, the CLI and setup offer the same Reconnect from it.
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
      - 'Only stored values are loaded: a connection variable holds none (holds_value, flow_sdk/schema/data_spec/credential_spec.py:115), so an agent never gets a connection''s token.'
      - Web apps and compute op commands start with the server's environment only, without the project's Credentials (start_process, flow_sdk/core/dev_server.py:158; command_env, flow_sdk/core/compute/exec.py:111).
    about:
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/core/dev_server.py
      - flow_sdk/core/compute/exec.py
  - text: When a variable or a Credential is needed and not there, the agent or code calls load for it directly, by variable name or by Credential; load puts it in the environment, or says what is missing and how to get it.
    basis: stated
    issues:
      - 'There is no load for a running agent: flow secrets run gives a value to one command and the next command does not have it (flow_sdk/cli/commands/secrets_cmd.py).'
      - A connection token expires, so a token loaded at the start goes stale in a long session unless load replaces it.
      - flow secrets run reads the environment, then a vault, never .env.local (read_from_vault, flow_sdk/secrets/active.py:220), so a value saved there after the agent started is not found.
    about:
      - flow_sdk/cli/commands/secrets_cmd.py
      - flow_sdk/secrets/active.py
  - text: Variable names are unique where they are loaded; setup detects a conflict when the second one is added and asks for another name.
    basis: stated
    issues:
      - A second Credential with the same variable in one scope is refused on save (_clash_in_scope, flow_sdk/builtin/credential_service.py:278), and setup does not offer another name.
      - 'The same variable in a Credential of Me and one of the project is not detected: both load together and the project''s wins silently (declare, flow_sdk/builtin/credential_resolver.py).'
    about:
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/builtin/credential_service.py
  - text: A source that declares only a type of connection gets its token directly, with no variable name.
    basis: stated
    about:
      - flow_sdk/ingest/credentials.py
requirements:
  - text: Load fetches a connection token each time from where the connection is managed, the hub or the desktop, so calling it again replaces an expired one.
  - text: Code that shares a process with other consumers, such as data sources in the server, gets its variables as a map for that call, with the same names.
  - text: 'Every process that runs a project''s code gets its Credentials: agents, terminals, web apps and compute ops.'
  - text: A running agent has a load command, by variable name or by Credential, that reads every store a value can be in.
  - text: Setup asks for another name when a variable is already used by any Credential loaded with it, Me included.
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
    issues:
      - 'A data source decides what to declare and where: only its auth.connector needs, and only into its project (_declare_connections, flow_sdk/builtin/data_source.py:1446); the declare component should take the source''s need and its scope.'
    about:
      - flow_sdk/core/oauth
      - flow_sdk/builtin/credential_service.py
      - flow_sdk/builtin/credential_resolver.py
      - flow_sdk/builtin/project_setup.py
      - flow_sdk/builtin/data_source.py
  - text: One function answers which scopes a source needs, and one answers whether a grant covers them, both by group.
    basis: stated
    issues:
      - 'Coverage is answered in five places: missing_granted (flow_sdk/core/oauth/provider_registry.py:1103) and an inline copy (flow_sdk/builtin/data_source.py:2975) by group; and without the group, Connection.validate_scopes (flow_sdk/connections.py:189), used by readiness (flow_sdk/builtin/readiness.py:377) and credential status (flow_sdk/builtin/credential_status.py:261), the SDK and CLI connect (flow_sdk/core/connections/orchestrator.py:350) and flow connections test (flow_sdk/cli/commands/connections_cmd.py:162).'
      - 'Needed scopes are read from one place, declared_dependencies (flow_sdk/dependencies/declared.py), but three callers pick from it their own way and none answers by group: DataSource.connections (flow_sdk/builtin/data_source.py:537), requirements_of_source (flow_sdk/builtin/readiness.py:87) and wanted_scopes._scopes_of (flow_sdk/core/oauth/wanted_scopes.py:62).'
      - The scopes of a Credential's connection sign-in method are in none of them.
    about:
      - flow_sdk/core/oauth/provider_registry.py
      - flow_sdk/connections.py
      - flow_sdk/builtin/readiness.py
requirements:
  - text: 'Each component owns its job once: the connector component answers coverage, the Credential component declares, load obtains values, and a data source only states its need.'
```
