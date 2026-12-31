---
id: c3e9416c-2a1c-45d7-9e29-f0e813f29159
---

# Tags — the unified event bus

> **Delivery status lives in [flow-events.md](flow-events.md)** — the phased
> worklog. The consolidating envelope name is **`FlowEvent`**; this document
> remains the language rationale.

One event language spanning the whole app, front and back: entity changes, filesystem
changes, flow-engine boundaries, worker/agent status, compute-node liveness, and UI
interaction all speak it. The journey engine, triggers, and any future recorder are
ordinary subscribers.

**Naming rule (grep-able):** anything with `tag` in its name is the unified system
(`on_tag` / `onTag`, `emit_tag` / `emitTag`, `<family>_on_tag.py` / `<family>.onTag.ts`, `tag_msg`). Anything named `event` / `message` / `op` is legacy.

## Tag — a free ontological string

```
tag := dot-separated path, optionally prefixed with an ontology name
```

- **The bus does not interpret it.** A tag is just the event name — an opaque string
  matched segment-wise. No category/kind grammar, no closed taxonomy enforced by the
  system.
- Dot-separated so patterns can match by prefix: `entity.updated`, `flow.step.done`,
  `ui.clicked`, `myapp.onboarding.finished` — all equally legal.
- An ontology prefix namespaces vocabularies (a core ontology vs. app/user-authored
  ones) without the bus knowing or caring.
- Naming conventions (e.g. the core `entity.` / `ui.` / `flow.` / `agent.` / `node.` /
  `fs.` families below) live in the ontology as documentation — evolvable without
  touching the bus.

The string grammar itself has one owner: `flow_sdk/tags/grammar.py` and its byte-parallel
twin `ts_sdk/src/tags/grammar.ts`, pinned by the `grammar` section of
`tests/fixtures/flow_event_contract.json`. It serves every dot-separated vocabulary —
bus tags, subscription patterns, and the Artifact/Deployment `kind` ontology
(`worldview/ontology.py` and `models/Kind.ts` are compat shims over it). Two match
semantics live there and are never merged: `tag_matches` (subscription glob, `*`
segments, trailing `*` = suffix) and `tag_is_within` (hierarchy prefix — `workload`
contains `workload.service.http`).

## Taxonomy layer — describes, never routes

A tag name can also be *blessed*: given a `Tag` entity (`flow_sdk/builtin/tag.py`)
carrying a title, description, and namespace ownership. This is enrichment, not
registration — **the system works entirely with anonymous tags**, and law 1 holds
unchanged: the bus never consults an entity to route.

- **Identity is the name.** `id = mint_uuid("tag:<canonical name>")` (uuid5), so
  blessing the same name on any instance — or long after it was first emitted
  anonymously — converges on the same entity, and hub sync dedupes for free.
- **Resolution is wiki-link-shaped**: `definitions().of(full name)` answers a definition or
  `None` (`flow_sdk/tags/definitions.py`). `None` is a supported state, and looking a name up
  **never mints**: an event storm must not become an entity storm. A definition is made by a
  seeder, by a person, or by attaching the tag to something ([below](#the-tag-interface)).
- **The hierarchy is derived, never stored.** `grammar.tag_tree` reconstructs
  parent/child from the dot-path, including implied intermediate names. There is no
  tag-edge table.
- **System vocabulary** ships as `SYSTEM_TAG_SEED` and is upserted at server startup;
  `RESERVED_ROOTS` (derived from that seed) blocks non-system creation under a system
  family. The gate is entity save-validation keyed on in-process seeding provenance —
  never a client-writable field, and never the bus.
- **User worlds** take a `--<namespace>--` first segment (`--acme--.orders.created`).
  The marker is legal only as segment 0; global uniqueness is a hub concern, not a local
  one. `grammar.split_namespace` reads it and `grammar.join_namespace` writes it — one
  owner, with a TS twin each and both directions pinned by the event-contract fixture.
- **The kind ontology uses the same marker**, and is its first live consumer: an
  externally authored asset declares an `ns` and every shape its code registers is
  prefixed with it, so a user-written driver cannot claim a kind a shipped one already
  names. **Ours is the default and it is silent — `--flow--` is never written.** See
  [`ontology.md`](ontology.md).

## Binding things to tags — the carriers ARE the store

Things point *at* tags; nothing points back. The join is derived at query time, so a
moved file or renamed doc can't leave a dangling edge.

| Carrier | Where | Binds |
|---------|-------|-------|
| an entity's `tags` field | EVERY entity type | the entity to what it is about |
| a statements block's `tag` | a doc's text ([lw.md](lw.md)) | the doc to what the block states |
| `tag` capsule (line-comment block) | a source file | code to the subjects it implements |
| `[[dot.tag.name]]` | any wiki body | a mention, drawn as the tag in the markdown editor ([below](#a-tag-in-the-text-of-a-doc)); it does not tag the doc |

### An entity's `tags` — the one classification field

`Entity.tags` is a list of tag names: what the thing is ABOUT, many, attached. (Its
`kind` says what shape it IS: one, derived — [`ontology.md`](ontology.md).) There is
no second field: `labels` is gone, and the two things it held have their own
(`Annotation.subkind`, `User.desktop` / `name_overridden`).

- **A stored tag is always valid.** Every way in — a file header, an API save, the
  CLI — converts through `grammar.to_tags`: `Meeting Notes` becomes `meeting-notes`,
  `project/alpha` becomes `project.alpha`, what cannot be a tag is dropped. `to_tag`
  is the lenient door for a name a person typed; `normalize_tag` stays the strict
  gate for a kind and for a `Tag` entity's name.
- **One write door:** `Entity.set_tags` (`add_tag` / `remove_tag`), reached as
  `POST|DELETE /graph/<type>/<id>/tags/<name>` (`<name>,<name>` adds several in one write) and `flow tag add|remove <name> <type-id>`.
  The action is `tags`, not `tag`: `tag` is an entity type.
- **Where the tag is kept follows the type.** A type whose file header declares
  `tags` (a doc, a task, a skill) keeps them in that file, so they travel with it.
  Every other type keeps them in the row and its record shadow (`Persist.TRUE`):
  private to this machine, never written into the asset's file, and back after a
  full index rebuild. Tags are not sent to the hub.
- **Attaching defines.** A name that has no definition gets one the first time a thing is
  tagged with it. A tag under a system root (`agent.review`) can be attached to anything and
  stays undefined: Flowpad's own names are not defined here. Attaching a name that was renamed
  attaches the new one.
- **Reading:** `Entity.has_tag("crm")` and the search `tags` filter match a tag or
  anything under it (`crm` finds `crm.lead`). `GET /api/v1/tags/names` lists the
  blessed names and the ones in use, for the input that suggests them.

A source file carries one `tag` capsule **per annotated position** (the name is
repeatable — see `docs/data-management/asset-capsules.md`), so a test module
points each of its tests at its own subject and every block reports its own line.

`flow tag <name> get [--mode line|block|full]` assembles that join for an agent:
blessed header plus ancestors, bound docs, every other tagged entity, capsule-carrying
code sites, and wiki mentions. The three modes are LLMIndex's summary tiers (`flow_sdk/llm_index/sizes.py`),
resolved without an LLM call. The `tag-context` skill teaches agents the trigger (a
capsule or `tags:` in a file you are about to change) and the line → block → full
escalation. Asking for a tag includes its descendants (`tag_is_within`).
`flow tag create <name>` defines a name from the CLI (an existing definition is
left as it is), and the `tagit` skill is the writer that produces
both carriers at once — a rules doc plus a `breadcrumb.test.*` capsule on the
failing test it explains. Statement blocks ([lw.md](lw.md)) name
each other by tag too: a block's `tag` and `depends_on` follow this grammar.

The same derivation renders as a graph: the `tag` subgraph projection
(`flow_sdk/tags/graph.py`) emits taxonomy `child` edges (hierarchy) plus `bound` edges
(association, with a `via` property naming the carrier), with anonymous tags and code
files as ghost nodes. It is served through the generic entity-subgraph route
(`/api/v1/subgraph/{projection}`) and viewed at `/dock/tag/graph[/<name>]`.

**Tags** opens the browser at `/dock/tag/browse`. A tag card’s crosshair opens
`/dock/tag/browse/<name>` with the full tag path selected. The solid line points
to its parent. Dashed lines show other paths ending in the same name. Select
one to switch paths, or open the graph to see the selection in Atlas.

**Map** opens the full hierarchy at `/dock/tag/browse?view=map`. It shares the
tag browser’s data, search, filters and sort order. Zoom in to read crowded
branches, or search for a full path. Click a tag to open it in **Tags**.
Back and Forward restore the previous position and zoom. Clicking **Map**
from **Tags** centres the selected tag.

### The tag interface

Everything that changes tags goes through one interface, the same three times: `Tag` in Python
(`flow_sdk/builtin/tag.py`), `/api/v1/graph/tag/<call>` over HTTP, and `Tag` in the TS SDK. All three are held to
`tests/fixtures/tag_ops_contract.json`.

| Call | Does |
|---|---|
| `Tag.tree(project=)` | every tag of the ontology, defined or in use, with how many things carry it |
| `Tag.usage(name, project=)` | where the tag and those under it are kept: what a rename would change |
| `Tag.define(name, project=, …)` | makes the definition when there is none; never overwrites one |
| `tag.edit(…)` | title, description, color, icon, status |
| `Tag.rename(name, new, project=)` | the tag and those under it, everywhere in its ontology |
| `Tag.remove(name, project=, detach=)` | the definition; `detach` also takes it off messages and turns its automations off |
| `item.replace_tag(old, new)` | one tag in another's place, in one write |

- **A tag belongs to an ontology, and an ontology is a namespace.** Written bare on a thing in a project it is that
  project's (`--flow_drops--.orders`); on a thing in no project, a message above all, it is the person's own. So two
  projects can use one name for two tags, and a rename in one never touches the other. `--acme--.x` is acme's from
  anywhere, and follows acme's rename. `project` says where the name is written.
- **Definitions are kept at the full name.** One made before projects had their own has no namespace: it stays as it
  is, and is what a project reads until it has its own.
- **A rename checks everything first, then writes the rows in one transaction, then the files one by one.** Only the
  names in a file change (`tags/doc_text.py`), and nothing is committed to git. A file that could not be changed is in
  `failed`; the same call again finishes it. The old name stays as a pointer to the new one (`alias_of`), and renaming
  back works. It never merges two tags and never moves one under itself. Message provenance, the queue and removed
  tags follow without an automation running again.
- **Status** says who stands behind a tag, like a statement's basis: a person makes it `stated`, an agent `proposed`,
  and an agent cannot mark one `stated`. `agreed` is across people: it is read-only here and refuses a rename. A tag
  from before has none.
- **The layers**, each importing only the ones below it (`tests/unit/test_layer_imports.py`): `tags/grammar.py` →
  `ontology.py`, `doc_text.py` (pure) → `definitions.py` (what the database says) → `carriers.py` and
  `stream_inbox/tag_carriers.py` (each place a name is kept: find it, rewrite it; `usage` and `rename` walk the same
  list) → `builtin/tag.py` → `app/actions/tag_action.py`. A new place that keeps tag names needs a carrier.

### The quick edit

One small menu changes a tag wherever it is shown: `ui/src/components/tags/quick/`. A pencil inside the tag opens it
(on hover, on keyboard focus, always on a touch screen), and a **+** opens it to add one.

- **Pick** another tag: the ones around this one are listed (above it, beside each of those, right under it), this tag's
  own branch first at every level, and any other is found by typing. To add one, every tag is listed, the most used
  branch first.
- **Make** a new one: **+ New tag under** this tag and **+ New tag beside** it and each tag above it are rows of the list
  that are written in: click one, type the name, and Enter makes it there. Or type in the field on top: the name is
  offered at each of these places, and Enter takes the first row.
- **Edit** the tag itself: **Edit** on its row opens the form of the tag browser with the name in it. A changed name says
  "Renames it in N places" and Save renames it everywhere.
- **The parts:** `TagPill` (a tag with its pencil), `TagField` (a thing's tags with × and **+**), `QuickTagAt` (at a
  place that is not React's, like a card or the caret in a document). They take `project` (where the names are
  written), `root` (the branch to pick from; a message's is the classifier's) and `onPick`. They know nothing about
  what the tag is on.
- **Where it is:** a block's tag, the text of a doc, a message's tags, a Stream Inbox row, an item's details, an
  automation's tags, and the tag filter of an asset list (the tags of all projects, and none is made there). The tag
  browser and the map edit a tag with the same form, but not its name: they show all projects at once.
- **The layers**, each using only the ones below it (`ui/tests/unit/tag-layers.test.ts`): `Tag` in the TS SDK →
  `useTags(project)` → `tags/quick/` → the places above.

### The tag map

`/langit map <subject>` reads a subject's documents and shows the tags that cover them on a screen beside the chat. The
skill (`langit/scripts/tag_map_ctl.py`) writes one file, a `tags.map` value (`TagMapSpec`: the subject, and per tag its
name, title, description and documents); the Tag map screen (`ui/src/components/tags/map/`) lays it over the project's
tags. The tree, the card, the form and the Delete question are the ones the Stream Inbox tags and the tag browser use.

- **A tag the project has** is shown as it is now, with its status and the things it is on. Edit and Delete are the
  tag interface above, so they change it everywhere. What carries a deleted tag keeps the name.
- **A new tag** is only in the file: dashed, and marked `new`. The project does not know it. **+**, Edit and Delete
  change the file at once, so nothing is lost when the agent is asked for a change; it works in the same file.
- **Approve** saves the tag as `stated`, with the new tags above it, and puts them on their documents. It is the
  person's click: an agent's own tag calls can write only `proposed`.
  Approving a group does not approve the tags under it: that is **Approve all** on its card, and on the whole map.
- **The tag's icon is a toggle**: dashed, a click approves the tag; full, a click takes only that tag back: off its
  documents, out of the project, and `new` again. A tag the project already had, or one that anything else carries
  since, has a plain icon.
- **Delete** a new group, and what is under it stays: its place is then only a name, which no approval saves.
- **Drag a tag onto another** to move it there with everything under it (the Stream Inbox tags too: one tree,
  `TagTree.tsx`). A new tag moves in the file. A tag the project has is renamed everywhere, so that asks first.
- **The file holds what is not saved yet.** A document a tag was put on moves from its `items` to `approved`, which only
  the undo reads. What is left on a saved tag is what an approval did not reach: the card says so, and Approve again
  finishes it.

Desktop only, like the tag browser.

### A tag in the text of a doc

`[[crm.lead]]` or `[[crm.lead|the new customer]]` in a title, a heading or plain text is an ordinary wiki link in
the file, and stays one in the editor's document. The markdown editor only DRAWS it as the tag (its last part, the
whole name on hover) when its name is a tag; a click opens the tag browser on it.

- **A page wins.** A name that is both a page of the project and a tag is a page: `GET /api/v1/tags/names?project=<id>`
  leaves it out, and that list decides both what is drawn as a tag and what is offered.
- **Writing one** opens [the quick edit](#the-quick-edit) with the tags of the doc's project. The tags for messages
  (`stream_inbox`) are not offered in a project's doc, on a block neither; the same name can be made there.
  - **Add tag**, on the toolbar and over selected words. The words fill the field and stay as the tag's text:
    `[[crm.lead|the new customer]]`. It is off in code, in a link and across paragraphs.
  - **`#` and a letter**: the menu has no field, the typing stays in the doc. Enter takes only a tag that exists; a new
    one needs an arrow key or a click, so `#word` and a new line never makes a tag. Escape closes it for that word.
    `# ` is still a heading; nothing is offered in code, inside a link or for `#123`.
- **It is one piece**: the caret steps over it, and removing a part removes it all.
- **It is a mention.** The doc is not tagged by it, and the tag browser does not list the doc for it.

Code: `ui/src/components/milkdown-editor/plugins/tag-mentions.ts`, `TagMentionMenu.tsx`, `tags/use-tag-names.ts`.
Desktop only, like the tag browser.

### Statements: a document shown as its own type

A document with at least one statements block is shown as **Statements** (`statement_doc`) in the side list, its
tab, the address bar, Files and the tag browser. It stays a `markdown` row, with the same id: `TypeInfo.view_of`
names the stored type and the field that makes the difference (`Docs.statement_doc`, filled when the file is
indexed, never shared). `SchemaRegistry.shown_type` answers for a row, `GET /api/v1/assets/shown-types` lists the
documents, `useShownType` reads that in the UI. A search for `markdown` still finds every document; `shown=true`
leaves these out. The hub still shows them as Documents.

A block's tag opens the browser there, filtered to Statements; the pencil in it (Editor only) opens [the quick
edit](#the-quick-edit).
A row opens its document with `?at=<tag>`: at the first block with that tag or one under it. The editor drops `at`
once there, so Back returns to the reading place.

### What statements depend on and what uses them

A block names the tags it builds on (`depends_on`, [lw.md](lw.md)). What uses it is never written: it is read from
the other blocks. `GET /api/v1/tags/blocks?project=<id>` answers with every block of one project with its document,
and the links that lead nowhere (`missing`); the index says which files hold blocks, the files say what is in them. A
link to another project (`--<package>--.<tag>`) is never called missing. `useBlocks` reads it once per project and
again when a document with blocks is saved. `ui/src/components/tags/block-index.ts` derives the links and totals.

- **On the block:** "Depends on" and "Used by". In Editor, **+** adds a block, **×** takes one off, and a click on a
  link marked "not found" picks another in its place. A block that uses this one, directly or through others, cannot
  be added: that would be a loop.
- **Statements** at `/dock/tag/blocks[/<tag>]` shows a tag’s statements between **Depends on** and **Used by**.
  A parent tag with no statements of its own shows the individual statement count across its descendants.
  **Base statements** lists the tags that depend on none of the others shown.
- **Whose blocks**: the document's project, whatever project it is open in. Both browsers keep it in their address,
  `?project=<id>` (absent: the open project), and the window stays in the project it is in.
- **Tags**, **Statements** and **Map** keep the same tag in one tab. Statements belong to one project.
  Tags and Map cover all projects. On the hub a block shows its dependencies as plain labels.

## Incoming message classification and automations

Messages use the same `Entity.tags` field and Tag definitions as every other
entity. Classification puts a message under ONE tag of a tree: the setting `root`
(default `stream_inbox`) names the tree, and every nondeprecated Tag within it is an option
whose `description` is what it means — the instructions a person edits. The generic
classifier is `flow_sdk/tags/classify.py`: `classify(value, root)` asks the Decision API
one choice question and answers a `TagClassification` (`tags.classification`) holding
the full dot name; it never writes. "None of these" is always an option: the answer is
then OK with an empty tag and the message stays untagged. The Stream Inbox calls it with a `MessageContextSpec`
(`stream_inbox.message.context`, the message for now). The optional Flowpad message
vocabulary is enabled separately; it does not replace user tags or introduce a
`labels` field. Tag definitions carry an optional `color` and a `stream_inbox`
management marker; that marker does not restrict classifier eligibility.

**The classifier is an automation.** One seeded rule, `builtin_message_classifier`
("Classify incoming messages"), stands for it: it is listed first on the Automations
screen, its switch (`set_trigger_on`, like every rule's) says whether arrivals are
classified, and it cannot be deleted. It is never armed on the bus. It is the FIRST entry
of each arriving message's queue (an entry with no `tag`), moved with
`message_processing.classification`; it runs in-process and writes no run-history rows.
`POST flow_message/<id>/classify-now` classifies one message on a person's request,
whatever the switch says, and again after a failure.

**Dry runs.** `POST flow_message/<id>/classify` answers where a message would land and writes
nothing; its answer carries `run`, the decision as it happened (a `decision.run`: every tag's
probability, what was asked, the wire), which the `decision.run` viewer draws. The classification
table (ticked Stream Inbox rows, the tag editor's message picker, or a message's tag menu → Advanced → Classify) is
one such call per message. `POST flow_message/<id>/apply-classification` with `{"tag": <name>}`
makes an answer real on a person's request: the tag the classifier gave before goes, the new one
takes its place, tags a person added stay — and no automation is queued for it (a queued one whose
tag went is cancelled, as on any removal).

**The tag menu is for automating.** A click on a message's tag, in the Stream Inbox or on the message, offers **Create new
automation** and the wand, and lists the automations its tags start under **Automations** (this message's
own, not the other messages' of its conversation; each says the last thing it does, and a run that started a
session shows that session's **Open** button, with **Run again** once it ended). A message with no tags has a small run button: a dry run whose answer is applied at once (`classify`,
then `apply-classification`),
for held and sent messages too. The tags are changed right there, or in the row without opening the menu, with [the
quick edit](#the-quick-edit). Classify and Edit tags… are under **Advanced**, closed each time the menu opens. What is open is in
the URL: `message_tags=<message id>:picker[:advanced]`. An automation page opened from a list
carries that list as `back`, so Save returns to it with the menu open.

**Automate messages like this.** The Vibe wand in that menu, beside a received message's tags, and in its ⋮
menu, is a Vibe button: it opens a new automation's page, with the message's tag, beside a chat that asks what should
happen with such messages. The chat uses the `auto-stream-inbox` skill, which settles the tag, chooses a design and
fills in the form (`docs/automations.md`, "Built from a message").

Only new incoming messages enter classification. Historical imports and reads do
not backfill work, and outgoing/own-automation messages are excluded. A failed
classifier leaves the message editable: a person can still add tags and trigger
automations. A person's removal is remembered so an in-flight classifier cannot
put the removed tag back.

`Trigger.message_tags` binds an existing TAG automation to any of the named tags
or their descendants. Each message owns a persisted FIFO: a newly attached tag
appends matching automations, and each automation is admitted once for that
message, including when a later automation adds another triggering tag. This is
not `Trigger.fire_once`, which limits the lifetime of a rule. Removing the last
qualifying tag cancels queued work, not running work. A disabled/deleted rule is
checked again before execution. A failed automation is recorded and the queue
continues without automatic retries. Uncertain work after interruption is not
silently replayed. A person can run an entry that ended (done, failed, interrupted or skipped) again
(`POST flow_message/<id>/rerun-automation` with `{"entry": <id>}`): the same entry goes
back to queued with a new run id. Nothing else ever re-runs one.

**An automation that starts an agent** (`automations/then.py::starts_agent`) has two more conditions; a quick one (mark
as read, archive, a script) has neither, and goes first in the message's queue:

- **It waits for the message's project**, because its session belongs to that project: the conversation's own, that of
  the conversation it is grouped under, the one the message links to, or the one
  [filing](data-management/stream-inbox-projection.md#filing--a-new-message-gets-its-project-and-its-group) gives it. A
  rule that has a project of its own does not wait. No project found: the entry is `skipped` and says so; set the
  project and run it again. The wait holds up only that message, and survives a restart.
- **The classifier must be sure of the tag** (`message_tags.SURE`, 0.70). An unsure tag still goes on, and the entry is
  `skipped` with how sure it was. A person's own Classify or tag always runs.

A message rule's `then` is one agent, one script, or a sequence (`steps` + `ops`). The
rule page writes six step kinds: find the pull request (`find-pull-requests`), mark as read (the shipped block `mark-message-read`), archive (the shipped
block `archive-conversation`: the message's conversation leaves the Stream Inbox, in Flowpad, not at the mail provider; a new
message brings it back), run a script, run an agent with a prompt, and a bare prompt (run on the shipped
`prompt-runner` agent). An inline agent step is handed the message and stamped with the
run, exactly as the one-agent form is.

`FlowMessage.message_processing` is server-owned, machine-private state carrying
classification, assignment provenance, and queue history. Automation provenance
identifies the exact rule and run. Tag changes through the existing add/remove
actions, generic CRUD, or `set-tags` use the same entity mutation seam and publish
the resulting state to live clients. The stream inbox remains a single-line row; full
tag details and queue history are opened on demand.

Read or update instance settings through
`GET|POST /api/v1/graph/flow_message/classification-settings` using `enabled`,
`include_flow_tags` and `root` (`enabled` is the classifier rule's switch, moved through
`set_trigger_on`; the answer also carries its `trigger_id`). Ask where a message would land, without changing it,
through `POST /api/v1/graph/flow_message/<id>/classify` (the tag editor's Try panel). Replace a message's tags atomically through
`POST /api/v1/graph/flow_message/<id>/set-tags` with `{"tags": [...]}`.

The tags are changed through [the tag interface](#the-tag-interface); deleting one in the Stream Inbox is
`remove` with `detach`. A tag with no description is offered to the classifier by its name alone, and the tag
editor warns about it on the name. The root is offered only when it has a description.

The browser acceptance inventory is versioned in
`ui/tests/manual_regression/automations/message-tags-manifest.json`; its coverage
ledger fails when an approved screen or action has not been exercised.
Run `bash scripts/test_message_tags_browser.sh` with a local test hub running
(`MESSAGE_TAGS_SPECS=tag_to_automation` for the walk from a tag to an automation alone).
It creates a fresh isolated instance, replaces only external model/executor
boundaries, retains browser evidence and stops its own test processes.

## Target — what the event is about

- `target` = the **type:id of the event's entity**. Its own envelope field, separate
  from the tag.
- Target form (`type:id`, colon serialization) is the one identity syntax, used in
  `target`, `actor`, and `scope` entries. It is the existing API target-entity concept
  (`to_entity`, watcher-registry keys) promoted to the whole system.
- Non-entity subjects (a wiki word, a vfs path) are expressible — a target may name any
  resolvable thing — but the canonical case is an entity id.

## Envelope

| Field       | Type          | Rule |
|-------------|---------------|------|
| `id`        | uuid4         | minted at emit (standard minter); never rewritten on relay |
| `timestamp` | ISO-8601 UTC  | stamped by the emitter; ordering hint, not a guarantee |
| `tag`     | string        | the event name — free dot-separated ontological string |
| `target`    | target form   | the entity the event is about |
| `data`      | object        | payload; UI-originated events **never** carry user-entered values |
| `ctx`       | object        | correlation only — enriches, never gates |

## ctx

| Field    | Form | Answers |
|----------|------|---------|
| `actor?` | target form (`user:<id>`, `agentic_process:<id>`, `system`, `hub`) | who caused it — the one non-derivable attribution (user vs agent action) |
| `scope`  | list of targets, **innermost-first** | where in the world — same data and semantics as existing scope handling (`QueryRequest.scope`, role-walk-scope); doubles as the delivery-authorization input |
| `origin` | `app` \| `local_server` \| `hub` \| `sandbox` | which tier emitted — **required**; trust policy per tier (sandbox least trusted) |

No `emitter` field — convention: *the producing entity is the target or the innermost
scope entry.* No `cause` field. A relay never rewrites `actor`; `origin` reflects the
arriving hop.

## Bus API — identical shape, both SDKs

```
EventBus.emit(tag, target, data?, ctx?)                    # fire-and-forget; fills id/timestamp/origin
EventBus.on(tag_pattern, handler, {target?, scope?}) → unsub
```

- **Tag patterns**: segment-wise glob over the dot path — `entity.updated`,
  `entity.*`, `flow.step.*`, `*`.
- **Target / scope** are optional delivery filters, not part of the tag match —
  `target: "agent:1234"` (this one), or a trailing-`*` prefix glob: `agent:*`
  (any of the type), `dock:shell/*` (any pointer under the view);
  `scope: [project:X]`.
- **Sugar** (string/filter builders over the core, nothing more):
  - instance: `entity.on_tag("entity.updated", h)` → subscribe with `target = self`
  - type: `Agent.on_tag("entity.created", h)` → `target = agent:*`
  - emit: `entity.emit_tag(tag, data)` → target from `self`
- **Adapter files**: each legacy family gets a small, deletable bridge named
  `<family>_on_tag.py` (Python — dots don't make importable modules) /
  `<family>.onTag.ts` (TS) beside it.

### Another process's events — `POST /api/v1/tags/relay`

The bus is per process, and the app's bus is the one with the TAG triggers and the
clients. A process of the instance that is not the app — a project's server, a
trigger's `run_script` — puts its own event there by posting an envelope to the app:

```
POST /api/v1/tags/relay
{"tag": "user_app.qa.worker.silent", "target": "<type:id>", "data": {...}}
```

- **`user_app.*` is the family for such events.** Flowpad never emits it. A TAG trigger
  catches it (`"tag": {"on": "user_app.qa.*"}`), and the app's clients get it as a
  `tag_msg` frame.
- **Only the relayed patterns are taken** (`tags/relay.py RELAYED_TAG_PATTERNS`); any
  other tag answers 400. The relay is not a way to inject any tag into the app.
- `target`, `data` and `ctx` are optional and kept as sent. The app emits the event on
  its own bus, so it gets a new `id`.
- The app's port is in the instance's `server.json`. A gated instance (a cloud box)
  also wants its cookie-gate secret ([`cookie-gate.md`](cookie-gate.md)). Best-effort:
  if the app is not up, the event is lost.

## Laws

1. **The bus matches `tag` (+ optional target/scope filters); it never interprets
   meaning.** Semantics live in the ontology, not the transport.
2. **At-least-once, unordered across tags; handlers idempotent** (the journey's
   stale-cursor no-op discipline, generalized to a bus law).
3. **Handler isolation** — emit is sync-fast and never awaits consumers; one failing
   subscriber never blocks emit or peers.
4. **No durability in the bus** — persistence is a subscriber's job (the recorder
   pattern).
5. **Event ≠ proof** — an event says *check now*; state says *it's true*. Gating
   consumers (journey awaits, triggers) confirm against the store before acting.
6. **Cross-tier forwarding is by subscription, never ambient** — `app` → `local_server`
   only for declared patterns (allowlist); backend → app rides one WS frame,
   `message_type: "tag_msg"`. No click-storm crosses a boundary nobody subscribed to.

## Legacy adapters (the seven existing pipelines, mapped)

| Chokepoint | Emits |
|------------|-------|
| `DBEntity.save` / `notify_updated` / `delete` | `entity.created/updated/deleted`, target = `to_entity`, scope += `from_entity` — **dual-published**; legacy `data_op_msg` invalidation untouched |
| `fsop_watcher._fire` | `fs.added/modified/deleted`, target = the path's asset (or vfs ref); Triggers become `(pattern, target?, scope?)` subscriptions |
| `GraphWorkflowManager` boundaries (`_broadcast_*`) | `flow.started/waiting/done/failed`, target = the flow/journey entity, run/node detail in `data`; run-*internal* routing stays inside the engine; inbound, `inject`/`$external` = how a bus event enters a run |
| Worker status tick | `agent.status`, target = the AgenticProcess (status enum in `data`) |
| Heartbeat / hub link / compute registration | `node.connected/disconnected/heartbeat/status`, target = the ComputeNode — replaces today's three-mechanism spread |
| Hub bridge (`_dispatch_event`) | relays inbound hub events with `origin: hub`, `actor` preserved |
| UI: one global capture-phase listener on tag-annotated elements + the `openDock` chokepoint | `ui.clicked/navigated/signal`, target = the tagged element's resolved entity/named tag, `origin: app|sandbox`. One tag makes an element highlightable (wiki highlight), observable, and routable |

**Journey awaits collapse onto the bus**: `page_signal` → `ui.signal`,
`entity_query` → `entity.created` + confirm-predicate, `dock_reached` → `ui.navigated`,
`process_status` → `agent.status` — each filtered by target; `manual` stays the
universal escape hatch.

## Recorder (future, designed-for)

`EventBus.on("*", h)` writing envelopes to a sink — nothing more. The four existing jsonl
sinks (RunJournal `runs/*.jsonl`, the FSOp trigger-log, transcript jsonl, run I/O
records) are precedent instances of this subscriber shape. The no-input-values law keeps
it safe to exist. Not built now.

## Migration order (strangler — legacy message types keep working throughout)

1. Envelope + bus core on both sides + the `tag_msg` WS frame (contract tests first)
2. **Entity adapter** — one chokepoint, biggest coverage, concepts already match
3. Flow-engine boundary events
4. UI normalizer + journey awaits re-based on the bus (deletes the bespoke await
   machinery)
5. Compute-node liveness unification
6. Recorder interface stub
