# flow-js — calls by use case

All names are `sdk.*` after `import * as sdk from '/sdk/flowpad-sdk.js'` and `await sdk.initSdk()`.

## Records (entities)

```js
const task = await new sdk.Task({ title: 'Ship it' }).save(projectTypeId);   // ALWAYS with the project scope
task.status = 'done'; await task.save();
const p = await sdk.dataManager.getByTypeId(new sdk.TypeId('agentic_process', id));
```

- `save()` with no scope lands outside every project — the user's lists never show it.
- Read a type's real fields with `flow schema info <type>` before inventing any.
- Common: `Task` (`title`, `status` to_do|in_progress|done, `description`, `due_at`, `assignee`), `Project`,
  `Markdown`, `Agent`, `AgenticProcess`, `ComputeOp`, `Trigger`.
- Query: `X.query(new sdk.QueryRequest({type, query: new sdk.QueryFilter({match: {...}, limit})}))` — paging goes
  inside `query`, and `limit`/`order_by` need a `match`.

## Live updates — never poll

```js
const unwatch = await sdk.dataManager.watchQuery(new sdk.QueryRequest({
  type: 'task', scope: [], name: 'my-app-tasks', callback: (rows) => render(rows) }));   // first page, then every change
const off = ds.onRowsChanged(({ op, keys }) => reload());                                 // dataset rows
```

`watchQuery` resolves to the unsubscribe function, not the rows. Render from the callback; never patch a local
copy after a write.

## Dataset rows

`const ds = (await sdk.Dataset.forKind(kind, projectId))[0]` → `ds.query({match, q, order_by, limit, expand})`
(`{rows, problems}`; paths carry the slot: `input.stage`), `ds.count`, `ds.row(key)`,
`ds.put(key, {input}, {expected: row.version})` (409 = changed meanwhile), `ds.append`, `ds.putMany`,
`ds.deleteRow`, `ds.onRowsChanged`. Find a dataset by kind, never by id. The full table, links, counts and
rules: the **data-management** skill, `modes/app.md`.

## Files

`sdk.fsManager.readIfExists(owner, path)`, `.listDirectory(owner, path)`, `.writeFile(owner, path, text)` — `owner`
is the TypeId of the project (or asset) whose files they are; `new sdk.FSRef(path, node).open()`
shows a file in Flowpad. Upload a file the person picked: `sdk.fsStore.getState().uploadFiles(nodeTypeId, absDir, [file])`. Never build `/api/v1/graph/project/<id>/fs/serve/…` and `fetch` it; if you must frame a
served file, its URL goes through `framed()` (SKILL.md §4).

## Processes and agents

| need | call |
|---|---|
| the agent process this page belongs to | MCP-UI: `(await sdk.htmlPage()).process` (a TypeId); page-aware: `__FLOWPAD_PROCESS_ID__` |
| tell the agent what the page shows | `await proc.setDisplayContext(state)` (replaces it; under 64 KB) |
| send the agent a message | `await proc.enqueue(text, 'page')` |
| send the agent a long text (answers, feedback) | inline `assets/session-link.js`, then `await FlowpadSessionLink.sendFile(sdk, processId, {name, text, note: (path) => 'one line naming ' + path})` — a file in the session's input folder plus ONE line; `processId` is written into the page by its builder |
| copy text (the preview frame has no clipboard permission) | `await FlowpadSessionLink.copyText(text)` |
| open an agent's chat | `await agent.openChat(projectId)` → `AgenticProcess`, then `navigateHost({typeid})` |
| fork / open / close a session | `sdk.apiClient.post('/graph/agentic_process/<id>/fork', {visible})` → `{id}`; `…/<id>/open` `{instruction}`; `…/<id>/close` |
| show its terminal | `<iframe src="${framed('/win/shell/agentic_process-' + id)}">` |
| chat with a deployed agent | `sdk.AgentChat.forDeployment(...)`, `for await (const ev of chat.send(text))` |

A process relayed from another machine (`hub_route`) refuses fork/open from this one.

## Raw actions

`sdk.apiClient.get|post(path, body)` — path relative to `/api/v1`; resolves to the unwrapped `data`; a refusal
throws (read `e.response?.data?.message`, or `sdk.errorText(e)`). It sends the page-state key; `fetch` does not.

## Host and navigation

| need | call |
|---|---|
| this app / its project / the asset that contains it | `await sdk.resolveAppHost()` → `{app, subject}` |
| move the Flowpad tab | `sdk.navigateHost({typeid})` / `({address: '/dock/…'})`; `topLevel: true` opens it in its own tab, not beside the chat |
| an outside URL | `sdk.openExternal(url)` (http/https; opens in the person's browser) |
| talk to the parent | `sdk.postToHost({type, …})`, `sdk.onHostMessage(type, fn)` — no secrets in a host message |
| query options the dock passed | `sdk.appOption(name)` |

## Nano-app — one `.html` file with slots

A nano-app is a page that says what it is and can be shown in several places. A place is a **slot**; what the file puts
in it is its **widget**. The file carries its manifest and its widgets; the host asks for a slot with `?slot=`, or for
several in order (`?slot=notification,block`: the first the file has). A slot it does not have shows its page.

```html
<!doctype html>
<script type="application/json" id="nano-app">{"name": "review", "title": "Review", "input": "crm.lead"}</script>
<template data-slot="header">{{status}} · {{summary}}</template>   <!-- one line of TEXT, filled by the backend; no scripts -->
<template data-slot="block"><p>The block</p><button>Open</button></template>   <!-- inside a message or a section -->
<template data-slot="panel"><p>The panel</p></template>            <!-- beside what it is about -->
<main data-slot="page"><p>The page</p></main>                      <!-- a tab: the default, and what a bare browser shows -->
<script type="module">
  // Served by Flowpad there is no `api`, so this is `/sdk/…`; as a file in a browser its opener names the backend.
  const sdk = await import((new URLSearchParams(location.search).get('api') ?? '') + '/sdk/flowpad-sdk.js');
  const app = await sdk.nano.start();   // theme, the slot mounted, initSdk, its data read, its height reported
  app.slot;                             // the slot mounted: 'block', 'panel', 'page'
  app.input;                            // {kind, value}: what its STATE KEY names carries for it, or null
  app.saved;                            // what the app saved on an earlier visit, or null
  await app.save({ rejected: [] });     // keep plain JSON there: a reload and the other slot read it
  const open = document.querySelector('button');
  if (open) open.onclick = () => app.open('page');   // ask the host for the full page
</script>
```

**To open an app on a value**, an agent writes the file as `app.html` with `<input kind>.value.json` (`{"spec_kind": …, …}`)
beside it and runs `flow show file <folder>/app.html`. `app.save` keeps `app.saved.json` there. A copy with another name,
or one opened from the file tree, opens on nothing: `app.input` is null, and the page says so.

**The state key is the one thing an opener hands the app** (`?state=<key>`, SKILL.md §4). The key names what
carries the app (a message, or the `app.html` shown), and `app.input` / `app.saved` come from the backend through it — never a path in
the address, never a file the app looks for. So the same file opens in a message, in a tab, and as a plain
`file:///…/app.html?state=<key>&api=<backend origin>` in a browser ("Open in browser" builds that address).
Decisions a person makes in the app go through `app.save`, not page memory; work on Flowpad's data goes through
the SDK (`dataManager`, an entity's action).

`sdk.nano.start()` replaces `applyHostTheme()` + `initSdk()` — call it once, first. Write each slot as a whole:
the block's markup lives in its `<template>`, so query it only after `start()`. Keep the block short (its frame is as
tall as what is in it, up to a cap, then it scrolls inside) and size nothing in it by the window (`100vh`). Python reads the same file: `read_nano_app(html)`, `render_header(html, data)`
(`flow_sdk.core.webapp.nano`).

A nano-app from someone else runs **locked**: scripts and nothing else, with no key and no Flowpad API. It is handed its
value, hears its host with `app.on(name, fn)` and answers with `app.emit(name, data)`.

## Conversation app — a conversation shown through one `.html` file

```html
<main class="app"></main>
<script type="module">
  import { conversationApp, h } from '/sdk/flowpad-sdk.js';   // always locked: no initSdk, no dataManager
  const app = await conversationApp.start();
  app.onMessages(({ all, changed, removed, current }) => app.show({   // current: the message clicked, else the newest
    toolbar: [{ id: 'close', label: 'Close' }],
    actions: { [all.at(-1)?.id]: [{ id: 'rerun', label: 'Run again' }] },
    panel: { title: 'Findings', badge: 3 },                   // or null; draw it in the page yourself, with `h`
    page: true,                                               // it has a full page here: the person is offered Open
    notification: current && { text: 'Needs you', buttons: [{ id: 'yes', label: 'Yes', icon_name: 'check', tone: 'good' }] },
    fold: [],                                                 // ids drawn as one line
  }));
  app.onAction(({ id, messageId }) => app.proposeReply('…')); // only the person's own Send sends it
</script>
```

What a message is about, as data, is `message.value`: `{ kind, value }`, or null.

A button is data: `icon_name`, `tone` (`good` | `warn` | `bad` | `info`), `confirm`, `done`. `notification` is the notice that
the current message arrived; there the app is handed that message alone. `view: true` beside `buttons` (in `actions[id]` and
in `notification`) also draws the app there. `app.save(data)` / `app.saved` keeps something for the next visit.

Save it as a web app and choose it for a conversation with `await conversation.setApp(webApp)` (Python:
`await conversation.set_app(web_app)`); it is chosen for this computer only. `await conversation.assets.need(webApp)` says
to everyone in it that the conversation needs the app, and whoever installs it sees the conversation through it. Everything it can do:
`docs/snippets/conversation-apps.md`.

## Assets in a conversation — ask for one, give one

```js
const assets = conversation.assets;                       // Python: the same verbs; CLI: flow conversation asset <verb>
await assets.need(asset);                                 // this conversation needs it ('<type>-<uuid>')
await assets.request(typeid);                             // ask everyone; it installs by itself once shared
await assets.share(asset, { text: 'Here you go' });       // its files, with what it needs
await assets.install(typeid);  await assets.remove(typeid);
const lines = await assets.list({ wait: true });          // one per asset: state, requesters, local …
assets.onChanged(readAgain);
```

Any asset type. States and rules: `docs/snippets/asset-exchange.md`.

## Dev server

A Vite dev server proxies `/api` and `/sdk` to the backend, so the same imports work. Never replace the proxy with
a hard-coded backend URL. On a local Flowpad the dev page still needs `?state=` (open it from Flowpad).
