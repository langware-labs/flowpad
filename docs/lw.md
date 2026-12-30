---
id: 0c718911-f71b-4267-9109-c94feb163507
title: lw (langware) — statement docs
tags:
- lw
- lw.model
- lw.format
- lw.method
description: A project's langware is its statement docs — statements (architecture) and requirements
  (implementation) in fenced blocks, named and linked by tag into a dependency tree. The model, the
  format, the flow tag commands and the langit skill that writes them.
---
# lw (langware) — statement docs

A project's **lw** is its collection of statement docs and blocks, organised into a dependency tree
by tags, the way software packages are. The code is `flow_sdk/lw/`, the shapes are
`flow_sdk/schema/data_spec/lw_spec.py`, the commands are part of `flow tag`, and the `langit` skill is how a
design is recorded into it one statement at a time.

## The model

These are the owner's statements, in the owner's words (spelling fixed).

```statements
tag: lw.model
statements:
  - text: Langware is a collection of statement docs and blocks, organised into a tree by tag dependencies; think of it like software packages.
    basis: stated
  - text: A package is a project that exposes assets; its langware may be among them.
    basis: stated
  - text: Packages come with a different namespace ontology, the tag prefix --<package>--.
    basis: stated
  - text: Our root is --flow--; a namespace is not put everywhere, it is required only when another project's tags are used.
    basis: stated
  - text: Statement docs are plain docs, allowed to live anywhere in the project's docs.
    basis: stated
  - text: There is a single statement methodology and format across the Flow SDK.
    basis: stated
    issues:
      - In docs/breadcrumbs/ only the Invariants are statements; Expected behavior, Internals and Failure modes are prose.
      - docs/breadcrumbs/xml_entity_decode.md is not converted, its header is corrupted.
  - text: A breadcrumb references tags, blocks and docs; it is a separate linking mechanism from code to lw.
    basis: stated
    about:
      - flow_sdk/system_projects/flowpad_assistant/.claude/skills/tagit/scripts/insert_breadcrumb.py
```

```statements
tag: lw.format
depends_on:
  - lw.model
statements:
  - text: A statement is architecture; a requirement is implementation.
    basis: stated
  - text: A statement has no id.
    basis: stated
  - text: Statements live in a block as a list, and a single doc may contain several.
    basis: stated
  - text: A block and a doc have a tag, and they also have dependency tags.
    basis: stated
  - text: A statement does not have requirements; requirements are another list of the same block, shown as another tab.
    basis: stated
  - text: Pass means no violation of the statement; v1 does not handle verification.
    basis: stated
  - text: v1 does not have versions.
    basis: stated
  - text: A statement may contain file references.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/lw_spec.py
```

```statements
tag: lw.method
depends_on:
  - lw.format
statements:
  - text: Every statement is remembered and validated against the present.
    basis: stated
  - text: Every statement is crossed with past statements for conflicts or issues.
    basis: stated
  - text: Every statement updates the parts not yet discussed.
    basis: stated
  - text: A statement that contradicts the past is a required change and is considered true for the rest of the discussion.
    basis: stated
  - text: Only the owner's statements are recorded, and feedback on a statement is concise.
    basis: stated
```

## The format

The doc's header carries the doc's own tag and the tags it depends on:

```yaml
---
title: Unified machine access
tag: machine_access
depends_on:
  - access_keys
---
```

Each `statements` block carries its own tag, the tags it depends on, and a list of statements. A
statement has no id and no requirements.

````
```statements
tag: machine_access.remote_control
depends_on:
  - machine_access.connected_machine
  - machine_access.privileged_access
statements:
  - text: Remote control is flow connect with a node created locked.
    basis: stated        # proposed | stated | proven
    issues:              # checked against today; no issues = pass
      - Remote control uses only the first half of flow connect.
      - No node carries a "locked" setting.
    about:
      - flow_sdk/core/compute/hub_node.py:46
```
````

A statement may have **exceptions**: cases its owner allows although they break the statement. Only
`text` is needed (what is allowed, and when); `why` and `about` are optional.

````
```statements
tag: ids
statements:
  - text: An entity id is a UUID v4.
    basis: stated
    exceptions:
      - text: A read-only asset may have a v5 id made from its file path.
        why: It has no row to look up; the file is the record.
        about:
          - flow_sdk/api/api_types/identifier.py
```
````

An exception is not an issue: nothing is to be fixed, and a statement with exceptions still passes. A
case an exception covers is not written as an issue. A Flowpad older than this field refuses a block
that has it (the card shows the error and the source stays as it is), so projects that share docs
update first.

Requirements are a separate list of the same block: what must be built to make its statements
true.

````
```statements
tag: machine_access.remote_control
statements:
  - text: Remote control is flow connect with a node created locked.
requirements:
  - text: The node's creation config says "locked", and the worker enforces it.
```
````

A `test_debug` block: tagit's own fields (`sites`, `proven`) around the shared ones (`tag`,
`depends_on`, `statements`).

````
```test_debug
tag: breadcrumb.test.agent_activity_readout.rules
depends_on:
  - breadcrumb.test.live_frame_identity.rules
sites:
  - rel_path: ui/tests/unit/chat-activity-readout.test.tsx
    line: 49
    note: FAILING? read this tag's rules before editing
proven: 2026-08-13 · FLOWPAD-1980
statements:
  - text: The activity line takes the process and nothing else.
    about: ["ui/src/components/chat/ChatActivityReadout.tsx"]
```
````

| Field | In | Meaning |
|---|---|---|
| `tag` | every block | The block's name: a tag in the one grammar ([tags.md](tags.md)), unique in the project. |
| `depends_on` | every block | Tags this block builds on: a block's or a doc's. Another project's tag carries its prefix, `--<package>--.<tag>`. Optional. |
| `statements` | `statements`, `test_debug` | A list. Each has `text`; optional `basis` (`proposed` for the owner to accept, `stated` once the owner marks it so in the app, `proven` by a test or a root cause), `issues`, `about`, `exceptions`. |
| `issues` | a statement | What in today's code violates the statement, one sentence each. None means it passes. |
| `about` | a statement, an exception | The files it is about: `path` or `path:line`, from the project root. |
| `exceptions` | a statement | The cases its owner allows. Each has `text`; optional `why` and `about`. |
| `requirements` | `statements` | A list. Each has `text` only: what must be built to make the block's statements true. Optional. |
| `sites` | `test_debug` | The tests the rules are bound to: `rel_path`, optional `line` and `note`. |
| `proven` | `test_debug` | When the rules were proven, and the ticket when there is one. |

A doc's own tag is its header's `tag`, and what the doc depends on is its header's `depends_on`.
The header's `tags` list is every tag the tag index binds the doc to. Writing a
block lists the block's tag in the doc's `tags`, which is what binds the doc to that tag in the tag
index: `flow tag get <block tag>`, the tag graph and the `tag-context` skill find statement docs with
no index of their own.

A block is whatever a markdown reader sees as a code block whose language is `statements`
or `test_debug`: backticks or tildes, a fence of any length, indented up to three spaces (inside a
list item). A block shown inside another fence, as the example above is, is text and not a block.
The scan is `scan_fences` in `flow_sdk/lw/blocks.py`; cards (`flow_sdk/cards/`) read their
`card` fences with it too, and a `card` block is never an lw block.

## The command

These `flow tag` subcommands run in-process on the project that contains the current directory; no server is needed.
They read the project's `docs` folder (`--root <folder>` to point elsewhere).

```bash
flow tag blocks              # every doc that holds blocks, with its tags
flow tag check             # validate every block and every dependency
flow tag tree <tag>        # the dependency tree under a tag
flow tag show <tag>        # a block (or a doc's blocks), what it depends on, what depends on it
flow tag put --doc <path> --kind statements --tag <tag> --json '{"statements": [{"text": "..."}]}'
flow tag drop --doc <path> --tag <tag>
```

`check` fails on: a body that is not valid YAML or does not match its schema (an unknown field, an
empty list, a statement with an id or requirements), a tag used twice, a dependency that names
nothing, and a dependency cycle.
`put` replaces one block by its tag, or adds it at the end of the doc, and leaves the rest of the doc
as it is, line ends and the block's indent included; a refused `put` writes nothing, and two writers
of one doc take turns. A statement written without a `basis` keeps the one it has in the block, and a new one is
`proposed`. A `put` that would mark a statement `stated`, and a `put` or a `drop` that would reword, remove or
downgrade a `stated` one, is refused: its owner does that by hand, in the app. An exception the old block held
and the new one does not is printed in full, so one left out by mistake can be put back. `drop` is
refused while another block depends on the one being removed.
`tree` lists a shared dependency under each block that uses it, with its own dependencies only the
first time. Folders the indexer ignores (`node_modules`, dot folders, anything `.gitignore` names)
are not read.

A dependency on another project (`--acme--.orders.created`) is looked up in that project's lw: its
`docs` folder, or the whole project when it has none. `acme` is the `ns` in that project's manifest. Where
the project is comes from `--package acme=<its folder>`, else from this project's `flow.json`
dependencies, else from a running Flowpad. Nothing is downloaded. What `check` says:

| The other project | Result |
|---|---|
| is here and has the tag | OK |
| is here and does not have the tag | a problem |
| is in `flow.json` but not on this computer | a "not checked" note; the check still passes |
| is not in `flow.json` and not known | a problem: add it to `flow.json` |

Name the `flow.json` dependency after the namespace (`acme`, or `my-kb` for `my_kb`): when the project
is not on the computer, its name is all there is to recognize it by. `flow tag show` also prints the
blocks it depends on in other projects. To link to another project's page, see
[llm_wiki.md](llm_wiki.md#another-projects-page).

`tests/unit/test_lw.py` runs the check on this repo's docs.

### From an app

Three actions of the `tag` entity, under `/api/v1/graph/tag/<id>/`. They name a project and no doc.

| Action | SDK | Does |
|---|---|---|
| `GET statements?project_id=` | `tag.statements(projectId)` | Answers `{kind, block, path, revision}`; all null when there is no doc. |
| `POST put` `{project_id, kind?, block, expected_revision?}` | `tag.put(body)` | `flow tag put`. |
| `POST drop` `{project_id, expected_revision}` | `tag.drop(body)` | `flow tag drop`. The doc and its header stay. |

- The doc is the one that holds the tag's block, else the one whose own `tag` it is, else the first whose `tags` list it,
  else `docs/<tag>.md`, which a put creates when it is not there. As for the commands, a project with a `docs` folder is
  read only there; one that keeps its statement docs elsewhere gets the new doc at its root.
- When the tag's block is not valid, `kind` and `block` are null and a put is refused until the doc is fixed.
- `expected_revision` is the revision of the doc that was read, as `statements` or the last write answered it;
  null says there was no doc. Another revision is a 409 with the doc's `path` and `current_revision`.
- A refused put or drop is a 400 whose `problems` are the lines the command prints. Nothing is written.
- A write answers `{path, revision, removed_exceptions}`. The doc is indexed by then, so the tag's context lists it; when indexing
  failed, the answer carries a `not_indexed` warning (`warnings` in the SDK's result).

## Who writes it

- The **`langit`** skill records an owner's design one statement at a time: it writes the statement,
  lists what in today's code violates it, crosses it with the statements it depends on, and keeps
  the requirements that follow.
  `langit capture <topic>` starts from what is already built: it writes the rules the code and the docs
  already follow as `proposed` statements, in dependency order, and the owner decides them one after the other.
- The **`tagit`** skill writes a proven root cause as a rules doc whose bound tests and invariants are one
  `test_debug` block. The breadcrumb it drops on the failing test is the separate link from code to that doc's tag.

## In the app

The editor draws each block as a card ([renderable-fences.md](renderable-fences.md)).

- **Statements block.** The Statements tab lists each sentence and whether it is proposed, stated or proven.
  Bold, italic and `code` in a statement or an exception are formatted; other markdown shows as typed.
  What violates the statements today is the block's **Issues** tab, and the files they are about its
  **References** tab, and what must be built its **Requirements** tab; each has a counter and is
  there only when the block has any. Each statement carries its number in the block, the same on
  every tab. A file location
  written inside an issue is drawn as a chip: the file's name, the whole path on hover. **Analyze**, beside the
  Issues heading, has the chat beside the doc check those issues against today's code and update them in the block
  (only them); a doc that is not in Vibe enters it first. The block's tag is
  a chip at the end of the tab row (its last part; the whole tag on hover).
- **Exceptions.** An icon beside a statement's state says how many exceptions it has; a click opens the
  list under the sentence. In Editor mode each one is edited and deleted there and a new one is added
  (Cmd/Ctrl+Enter saves the form, Escape leaves it); a statement without exceptions shows the icon on
  hover, and a click opens an empty form. An open list and half-typed text stay when the card is drawn
  again; if someone else changed the same exception meanwhile, the form says so. In a `test_debug`
  block they are read, not changed.
- **Editing.** In Editor mode a click on a sentence makes it editable in place, as its raw markdown. A statement may run
  over several lines: Enter is a new line, a click away or Cmd/Ctrl+Enter keeps the change, Escape
  drops it, and the typed text goes into the block as it is. A `proposed` statement whose sentence is edited
  becomes `stated`. A click on a statement's badge changes its
  state (`stated`, `proven` or `proposed`). A row at the end of the Statements tab adds a
  statement, a line with a plus above, between or below the statements (on hover) adds one there, and each statement has a delete control on hover (the last one stays; undo brings one back). A click on
  the block's tag opens the tag tree; the tag picked replaces it in the block and in the header's `tags`, and
  a `depends_on` that names the old tag is left as it is (`flow tag check` reports it). Dependencies, issues and files are changed with `flow tag put` or on the Code tab.
- **`test_debug` block.** Its bound tests and when it was proven first, then the rules with `pass` or
  their issues and a chip per file.

The Code tab shows the YAML. Under the doc's title the editor shows the header's tag and what the doc
depends on.
