---
id: 12e6f532-51d2-4f5b-ac85-47286a238b36
---
# Asset exchange — asking for an asset in a conversation, and giving it

A conversation can need something a person in it does not have: a skill, an agent, an app, a channel, any asset with
files. The asset exchange says so, finds it, asks for it, gives it and installs it. It works the same for every type,
and knows nothing about what an asset is for.

```text
need       this conversation needs X            everyone sees whether they have it
request    I need X                             everyone sees who asks; whoever has it gets Share
share      here is X, with what it needs        whoever asked gets it installed
install    put X on this machine                from the hub when it is published there, else from the message
remove     take back what install put here
```

`need`, `request` and `share` are ordinary messages that carry one typed value (`asset_need`, `asset_request`,
`asset_share`: `flow_sdk/schema/data_spec/asset_exchange_spec.py`). A Flowpad too old to know them shows their text.
Nothing else is stored: what a line shows is read from those messages and from what is on this machine.

The Python fences run, in order, in `tests/unit/asset_exchange/test_guide.py`.

## 1. What a conversation needs

`conversation` is a `Conversation`, `skill` an asset of this machine.

```python
await conversation.assets.need(skill)

[line] = await conversation.assets.list()
line.asset.name     # 'release-notes'
line.needed         # True
line.state          # 'available': it is here
line.local          # its typeid on this machine
```

One line per asset, however often it is named. An asset nobody named has no line. One exception: an installed asset drawn
with an icon from a pack that is not here gets a line for that pack, with no message posted ([icons](../icons.md)).

## 2. Somebody asks, somebody gives

A person who does not have it asks everyone in the conversation. On the machine of whoever has it, the line names
them, and `share` sends the asset's files with what it needs to work (an agent's skills, sub-agents and MCP servers):

```python
[line] = await conversation.assets.list()
[who.name for who in line.requesters]       # ['Omer Katz']

await conversation.assets.share(skill)

[line] = await conversation.assets.list()
line.shared_with                            # ['Omer Katz']
```

On the other side:

```text
await conversation.assets.request("skill-<id>")     # the typeid a line names
await conversation.assets.install("skill-<id>")     # → its typeid here; `remove` takes it back
```

## 3. The states of a line

| `state` | Means | The person can |
| --- | --- | --- |
| `checking` | the hub was not asked yet | wait |
| `not_found` | neither the hub nor the conversation has it | request it |
| `requested` | this person asked and waits (`sent_to`) | wait |
| `install` | it can be had: `source` `hub` or `conversation`, from `source_name` | install it |
| `installing`, `failed` | an install runs, or ended with `reason` | wait, or install again |
| `available` | it is here, as `local` | open it; share it when `requesters` wait; remove it when `removable` |

## 4. The rules

- **The hub first.** A published asset is taken from the hub, else from the newest message that shared it. No access
  reads the same as not published.
- **Share brings what the asset needs**, the pack of its own icon included. The hub and an ordinary attachment bring the asset alone: an agent's skill comes
  with it only when it is published, or attached, too.
- **It lands** in the conversation's project, or for this person only when the conversation has none.
- **Whoever asked gets it installed** when it is shared, also when it was shared while they were offline. Nobody
  else does, and not twice: removed is removed. A download that stops says so, and Retry (or the files arriving later)
  installs it.
- **A sender this person has not approved** (their messages run no automation) can ask, give and be answered; what
  they give waits for Install, or for the approval.
- **Nothing is started.** What Flowpad itself would run once it is there (`TypeInfo.runs_when_installed`: a channel,
  a data source) waits for the person's own Install. An installed channel is then offered under "Add a channel".
- **Remove takes back only what Install added.** Files that were there before stay.
- **Only what the asset's file may hold is sent.** A channel is shared as its type, never as an account; files git
  keeps out are named first, and sent only with `include_gitignored=True`.
- **Which asset it is** is its maker's typeid. A machine finds its own copy by that id, by an earlier install, by its
  place in the same git repository, or by name when it ships with Flowpad (`possession.py`).

## 5. The same verbs elsewhere

```js
const assets = conversation.assets;                 // flow-js
await assets.need(skill, { text: 'Please get this one' });
const lines = await assets.list({ wait: true });
assets.onChanged(() => readAgain());                // an install moved on, or the hub answered
```

```bash
flow conversation asset list    <conversation>
flow conversation asset request <conversation> skill-<id>
```

In the app the line stands right after the message that brought the asset, and a copy is pinned on top while there is
something for the person to do (`ui/src/components/asset-exchange/`). Open goes to the asset's own screen; the app the
conversation is shown through opens its page there (`conversation-apps.md`). `text` is the person's own words, shown as their
message too; without it the line says it all.
