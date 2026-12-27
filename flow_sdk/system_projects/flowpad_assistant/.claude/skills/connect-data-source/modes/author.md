---
id: 94e1bd96-adda-45d6-ac5e-0356fa4ca5b3
---
# Mode: author — write a NEW source type

> **Ground rules (inline by design):**
> **1. Evidence, never events.** A 200 is not proof; `poll_now` only marks a
> source due, so "I polled" is never "items landed" — `flow source sync` is.
> **2. Read before you poke** — `poll_now` and `sync` clear `health`, `error_code`
> and `error_detail` together.
> **3. Never widen a wait, a timeout, or a retry to make something pass.**
> **4. Never destroy the user's data to fix a symptom.**
> **5. Credentials and invites are the user's step** — name the exact click.

First inspect installed and project drivers: can configuration select the requested
resource, or can that driver be extended without duplicating its transport? One provider's
related record endpoints normally belong to one configurable driver with several sources.
For that case or a consolidation, read [the configurable-driver recipe](../references/configurable-drivers.md).
Create a new driver only when none fits. Its output is ONE self-contained folder asset —
everything the source needs lives in it, and nothing is edited in `flow_sdk`, `ts_sdk` or `ui`.

`SC` means `python3 <this skill>/scripts/source_ctl.py`; `flow source …` is the CLI
over the same backend actions.

## What you are writing

```
<project>/agentic-assets/data_driver/<name>/
    data_driver.json          the manifest (DataDriver): presentation, kind, dependencies, the config form
    source.py                 exactly ONE concrete flow_sdk.sources.Source subclass — the registered source
    transport.py …            optional helper modules, imported relatively (`from .transport import …`)
    tests/test_<name>_source.py   the conformance kit + wire cases against a loopback double
    tests/matrix.py           its Double (a loopback provider) and its case in the data source matrix
    README.md                 setup, credentials, what a person must click
```

A source that should fetch through a worker is not authored at all: it is the
shipped `agent` transport, configured per `references/mapping.md`. Read
`docs/data-management/data-source-asset.md` (the manifest) and
`docs/data-management/data-sources.md` ("Adding a source") before writing.

## The manifest — the rules that bite

```json
{
  "schema": 1,
  "name": "wiki",
  "title": "Team wiki",
  "description": "Pages from the team wiki.",
  "kind": "datasource.api.wiki",
  "icon_name": "BookOpen",
  "dependencies": {
    "wiki-key": {"credential": {"name": "wiki-key", "schema": 2, "vars": {"WIKI_API_TOKEN": {"label": "API token"}}},
                 "vars": {"api_token": "WIKI_API_TOKEN"}}
  },
  "config": {
    "base_url": {"type": "text", "label": "Wiki URL", "placeholder": "https://wiki.example.com"}
  }
}
```

- `name` is the folder name and the registry key. It must not collide with a
  shipped source — the shipped one wins and your folder reports a `load_error`.
- `icon_name`, never `icon`.
- `dependencies` says what the driver needs, and its FIRST entry is the one its sources sign in
  with: `{"connection": {"provider", "group", "scopes"}}` (an OAuth connection),
  `{"credential": "<name>", "vars": {value_key: VAR}}` (a Credential by name) or an inline
  `{"credential": {name, schema: 2, vars}, "vars": {value_key: VAR}}`. Never a credential value,
  and never a config field: a config lands in `data_source.json`. The source reads what it
  declares from `self.credentials`. `auth` is no longer written — a manifest with it is refused.
- No `traits`, no `fetch.py`, no `FETCH.md` — all refused at load. Traits are
  ClassVars on the class.
- `config` holds FORM HINTS only — `type` (the widget: `text` `lines` `csv` `number` `path`),
  `label`, `hint`, `placeholder`, `advanced`, `account_key`, `choices`. The rules (required,
  pattern, default) are the class's `Config`, and the two must name the same fields.

## The class

```python
from typing import Annotated

from pydantic import StringConstraints

from flow_sdk.sources import CollectionSource, FeedItemData, RecordSource, SourceItemSpec
from flow_sdk.sources import http
from flow_sdk.sources.config import SourceConfig


class WikiConfig(SourceConfig):
    base_url: Annotated[str, StringConstraints(pattern=r"^https?://")]   # required: no default


class WikiSource(RecordSource, CollectionSource):   # the family first
    provider = "wiki"            # = the manifest's name
    Config = WikiConfig          # its fields = the manifest's config keys
    durable_cursor = False       # True only when the provider can resume from your cursor string
    lists_everything = False     # True when a full listing is the WHOLE collection (a table, a CRM object): records gone
                                 # outside are removed here -- an EMPTY listing too, so _scan must RAISE on an outage, never return []
    page_size = 200              # the provider's own page: a traversal is ONE _scan, paged from it (MAX_PAGE_SIZE = 1000)
    pages_per_pass = None        # 1 when the provider's rate cap allows one request per interval

    def query(self):             # the ONE stream this source reads, from its config
        return None              # or a DataQuery built from self.config

    async def _scan(self, query):
        token = self.credentials.value("api_token")
        ...                      # list pages → [(key, raw), ...] sorted by key; let http errors raise.
                                 # NO ANSWER IS NOT "NO ROWS": a source that lists everything and returns []
                                 # removes every stored record -- raise SourceUnavailable when the body is not a listing

    async def _lookup(self, key): ...
    def _item(self, key, raw) -> SourceItemSpec: ...

    # A SYSTEM OF RECORD (a CRM, a tracker) also writes back -- implement all three (`Mutable`); the type
    # `create` names (a RecordData subclass) is what `create_item` checks a new record against. A driver
    # of the `record` family that is `Mutable` AND lists its records (`iterate`) is a SYSTEM OF RECORD: a
    # dataset whose `data_source` is one of its sources holds the fields its kind marks `truth` there
    # (exactly one `"truth": "soc.external_id"`), every read pulls the records, and the app's writes to
    # truth fields reach the system through these (the data-management skill's `references/stores.md`;
    # in a repo checkout also docs/data-management/dataset-stores.md)
    async def create(self, data: WikiPageData) -> SourceItemSpec: ...
    async def update(self, origin, changes: dict) -> SourceItemSpec: ...   # changes = the system's own field names
    async def delete(self, origin) -> None: ...
    # A write that takes SEVERAL calls (the record, then its links) answers the record it made even when a
    # later call failed: `SourceItemSpec(origin, data, warnings=("2 links were not set: …",))` -- never an
    # exception, which loses the record the system now has and makes the retry a duplicate. EVERY verb:
    # an `update` that changed the record and then failed to set its links answers warnings too. The
    # READ-BACK counts: when the write succeeded and re-reading the record fails (a rate limit), answer it
    # from what the write itself returned, with a warning -- the record exists.
    # NEVER INVENT A VALUE for a field the system owns (`stage or "prospect"`): record what it has, None
    # when it has none -- an invented value lands in a row as if the system had said it.

    # A FILE STORE (a drive, a bucket) can hold a dataset's rows as files: implement `RowFiles`
    # (flow_sdk.sources.protocols) -- list_files / read_file / write_file / delete_file, each write and delete
    # conditional on `expected` (the version read, or "" for "must not exist"; a mismatch raises
    # `sources.Conflict` and changes nothing) -- plus the classmethod `rows_within(config, path) -> dict`, which
    # places a dataset's folder (`path`) inside a source's config (join a folder path, a prefix). Its sources
    # are then OBJECT STORES: a dataset's `data_source` or a project's `flow.json` `data_store`, and they show
    # in the dataset editor's Move… picker (`DataDriver.holds_rows`). Prove it with
    # `sources.testing.check_row_files`; `MemoryRowFiles` is the in-memory double. The shipped `s3` and
    # `gdrive` drivers are the templates.

    # A system that POSTS changes: take them, and a change outside lands at once instead of at the next poll
    # (docs/data-management/data-sources.md, Webhooks): webhook_challenge / webhook_account / events_from_webhook
    # (+ webhook_authentic(headers, body, credentials, url); url is the address called, for a provider that signs it).
```

**Pick the family first — it is what the items ARE, and the loader refuses a class that extends
`Source` directly:**

| Base | Items | Lands as | `reflect` in the manifest |
| --- | --- | --- | --- |
| `ObjectSource` | files (`FileItem`) — a folder, a bucket, a drive | files on disk, indexed as assets | `["none", "copy"]` (filesystem modes) |
| `RecordSource` | records (`RecordData`, e.g. `FeedItemData`) — a feed, issues, rows | `SourceItem` rows, updated in place | omit it (`["record"]`) |
| `MessageSource` | messages (`MessageData`) in conversations — mail, chat | `SourceItem`s threaded into the stream inbox | omit it (`["record"]`) |

A message channel (`MessageChannel`; `MessageSource` is its old name) must send (`send`/`reply` +
`message_for`) and state what it can do in ONE value, every field filled — there are no defaults, and
the loader refuses a channel whose value and code disagree (`docs/message_channels.md`):

```python
from flow_sdk.sources import Arrival, Calls, ChannelCapabilitiesSpec, History, Link, People, ReadState, Seen, Threads
from flow_sdk.sources.files import FileSupport

class WikiChatSource(MessageChannel):
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL}),   # POLL needs `fetch`; PUSH needs `events_from_webhook`
        history=History.FORWARD, threads=Threads.NATIVE, thread_read=False,
        send_new=True, reply=True, send_into_thread=True, recipients_max=1,
        people=People.NONE,                               # RECIPIENTS is email's Cc
        files_in=False, files_out=FileSupport(),          # files_in needs `open`
        reactions_in=False, reactions_out=False, reactions_per_actor=0,   # out needs `react`/`unreact`
        read_marking=False, read_state=ReadState.ARRIVAL, keeps_unread=True,
        edits=Seen.NEVER, deletes=Seen.NEVER, echoes_sends=True,
        permalink=Link.ITEM, verify=True, picker=False, calls=Calls.NONE, account_key="channel",
    )
```

`send_new=True` only when a person with no conversation yet can be written to by address: it puts the channel in New
conversation. A send that needs a ticket, a channel or a thread that already exists is `False`.
**A pull never changes what the owner has read there.** Read without marking: a call that does not mark, a mailbox
opened read-only, no "mark as read" of your own. Where reading marks a message whatever you do, mark it unread again
in the same pass. Only where that is impossible too, `keeps_unread=False`. `read_state` says whether the provider tells
you what the owner has read: put it on each message (`MessageData.read`) for `ARRIVAL`, and hand out later changes as
`ReadItem`s for `FOLLOWED`.
Say `False` / `NONE` for what the provider lacks; never set `replies`, `quotes`, `files`,
`reactions_per_actor`, `pages_backward` or `identity_config_key` yourself — the value sets them.
One provider with two kinds of stream is two drivers (the shipped `jira` reads issues as records;
their comments, as messages, would be a separate driver).

One source reads one stream: a config names ONE feed, channel, drive or prefix,
and a person watching three adds three sources. Implement only the protocols the
provider honours — `fetch(cursor)`/`iterate()` to list (the query is `self.query()`,
never an argument),
`send`/`reply` plus `message_for` for a channel, `open` for bytes, `verify` for a
setup step. Everything the application needs to know about THIS source is the
class's own method (`build`, `configure`, `query`, `origin_id_for`,
`permalink`, `webhook_*`) — never a table elsewhere. Import the public SDK
(`flow_sdk.sources`, `flow_sdk.connections`, `token_for`), never another asset.

## The tests, in the folder

- `tests/test_<name>_source.py`: `checks_for(WikiSource)` from
  `flow_sdk.sources.testing` over a `local_http_server` double
  (`flow_sdk.ingest.testing`), plus the wire cases (paging, errors → the right
  health). Import the class with
  `WikiSource = asset_module("wiki").WikiSource` (`flow_sdk.ingest.driver_registry`).
  Name the file `test_<name>_source.py` — test module names are global.
- A message channel's `Double` implements `ChannelDouble` (`flow_sdk/sources/testing/double.py`), plus
  `fail_next(status)` when the channel polls, and `read` / `unread` when it also says what the owner has read. The shared suite then runs it — the behavior and stress
  cases its capabilities select (a 500-message burst, late replies on old threads, a failed read):
  `uv run pytest tests/unit/test_message_channel_suite.py --long -k <name>`. A channel is done when
  those are green; do not write your own copies of those cases. A channel people call implements
  `CallDouble` (same file) instead: the call cases (order, a stranger refused, 8 calls at once) then run.
- `tests/matrix.py`: a `Double` — the provider over a loopback socket, with `config`
  (including any base-URL seam the driver reads), `secrets` keyed as the sign-in dependency's `vars`
  names them, `deliver(text, sender=…)` and `sent()` — and `case(monkeypatch, tmp_path)`, a
  context manager over it yielding `{"config": …, "fields": …, "min_items": …, "send": …,
  "double": …}`. A message driver's `Double` is also what the stream inbox channel matrix
  and the browser doubles process (`tests/e2e/channel_doubles.py`) read through.

## What the person sees

A source draws nothing by itself: its items show as plain rows and messages. Each place it can draw in is a **webapp
nested in the source's folder**, `<source folder>/agentic-assets/webapp/<name>/` = `webapp.json` + `index.html`. The
`kind` says where it shows. Add one only when the plain screen hides something the person needs.

| `kind` | where it shows | use it when |
|---|---|---|
| `application.web.editor` | "Open editor" in the source's menu | its settings or items need more than the generated form |
| `application.web.conversation` | with every conversation of the channel: a panel beside it, a full page, buttons, folded messages | the messages add up to something: a table, a status, a to-do list |
| `application.web.viewer` | a value of a kind, wherever it is shown | one item is more than its text: a card, a chart |

```json
{"name": "editor", "kind": "application.web.editor", "build": "."}
```

- **Editor**: `import { mountSourceEditor } from '/sdk/flowpad-sdk.js'; mountSourceEditor();` is the shipped one (form,
  items, dataset).
- **Conversation app**: nothing to wire. The channel takes the one conversation app in its folder, and it travels with
  the source. A channel that only declares `actions` gets their buttons with no app at all.
- **Viewer**: its `webapp.json` also names what it shows, `"views": [{"kind": "<kind>", "shows": ["single"]}]`.
- **Buttons** for what a person can do to a conversation (approve, close) are the channel's `actions`, not an app's.
- How to write each one, and the slots one file can fill (`header`, `block`, `panel`, `page`): the `flow-js` skill;
  for a conversation app also `docs/snippets/conversation-apps.md` (repo).

What a conversation app of a source can and cannot do:

- It runs locked: no Flowpad API, no request, no image or font from outside. It reads the messages it is given, and
  `message.value` for the value one carries. Other actions by name are for apps that come with Flowpad.
- It hears a change only of what it is given: a message edited in place arrives again when its text, files or mark
  changed, not when only the value inside its file did.
- `app.slot` is `panel` only when the file has a `<template data-slot="panel">`. Without one the same page is drawn in
  both places and always says `page`: tell them apart by width.
- Write what people wrote with `h(...)`, never as HTML.

## After writing

1. `flow record index <project> --types data_driver` — point it at the
   PROJECT, not the source folder.
2. `flow source types` — the new name must appear with an empty `load_error`. A
   non-empty one names the problem (no `source.py`, two classes, an import error,
   a taken name); fix it and index again.
3. `flow source create <name> --config k=v …`, then the gates, each with evidence:
   `flow source verify <id>` → `flow source sync <id>` (health `ok`) →
   `flow source items <id>` (the records are there) → for a channel
   `flow source send <id> --to … --text …` and `flow source reply <id> <item> --text …`.
4. Run the folder's own tests (`pytest <folder>/tests`). Never report a source as
   connected when `flow source sync` has not returned `ok` with items.
