---
id: dbca46b5-dba1-4e7d-a0fc-882bcb851cb2
---
# Connections — Python SDK and CLI

Connections are the OAuth providers published by this instance. Python, the
CLI and the Connections screen read the same catalogue; a Hub plugin therefore
appears in all three without being added to an SDK list.

Pinned by `tests/unit/test_connections.py` and
`tests/unit/test_connections_cli.py`.

## Connect from a Python REPL

Start an async-capable standard Python REPL:

```console
$ python -m asyncio
asyncio REPL ...
>>> from flow_sdk.connections import get_connections
>>> connections = await get_connections()
>>> [(c.provider, c.connected) for c in connections]
[('flowpad_account', False), ('claude', True), ('codex', True), ('copilot', True), ('opencode', False), ('anthropic', False), ('atlassian', False), ('flowpad', False), ('github', False), ('gitlab', False), ('google', False), ('linear', False), ('slack', False)]
>>> slack = next(c for c in connections if c.provider == "slack")
>>> slack = await slack.connect()
>>> slack.connected
True
>>> (await slack.test()).ok
True
```

`connect()` opens the provider's standard browser or device flow. If the local
Flowpad service is already healthy, it is borrowed and left unchanged. If it is
down, the SDK starts it for the callback and verification, then restores it to
down. A Hub-owned provider also runs the standard Flowpad sign-in first when
this instance is not logged in. The returned `Connection` is a new immutable
row; the original object is not mutated.

`connected` means a usable credential is held. `test()` makes the read-only
provider call that proves it still works.

## Connect from the CLI

```console
$ flow connections list
flowpad_account	flowpad	disconnected	FlowPad
claude	harness	unknown	Claude

$ flow connections connect slack
{"ok": true, "provider": "slack", "connected": true, "identity": "me"}

$ flow connections list
flowpad_account	flowpad	disconnected	FlowPad
claude	harness	unknown	Claude
slack	oauth	connected	Slack
```

Each row is `provider`, `kind`, `state`, `display_name`, tab-separated. The list
is what this box holds, so an unconnected provider appears only after it connects.

A provider that serves several services signs in per **group**, and may hold several
**accounts**; a row is then `provider:group`, with the account's address at the end:

```console
$ flow connections connect google --group gmail
$ flow connections connect google --group gmail --add-account
$ flow connections test google --group gmail --scope https://www.googleapis.com/auth/gmail.modify
$ flow connections disconnect google --group gmail --account me@example.com
```

`--scope` (repeatable) asks for more than the group's own scopes; a held sign-in that already
carries them runs no new consent. In Python, `await Connection.get("google", "gmail", account="me@example.com")`
selects an account by address or stable key. Its `token()`, `connect()`, `test()` and `disconnect()` stay
on that account. Omitting `account` selects the group's first account.

Use `--json` for a machine-readable list or error. Browser instructions and
progress use stderr; credentials, tokens and callback state are never printed.

## Require and use a held connection

```python
from flow_sdk.connections import NotConnected, TokenUnavailable, get_connections, require

try:
    slack = await require("slack")
except NotConnected:
    slack = next(c for c in await get_connections() if c.provider == "slack")
    slack = await slack.connect()

try:
    token = await slack.token()
except TokenUnavailable:
    token = None  # Use the SDK driver/block; this provider keeps its token on the Hub.
```

`require()` is intentionally a cheap credential gate for blocks and drivers;
it does not call the provider. A provider that works through the Hub but does
not permit raw-token export raises `TokenUnavailable` from `token()` rather
than pretending it is disconnected.
