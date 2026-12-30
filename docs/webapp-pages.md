---
id: 7c5420a7-a532-4e8a-889a-9765cc980345
---
# Pages: what a page is, its key, and who lets it in

A page that runs in Flowpad can do anything the person can do there, commands included. So every page has an
identity, a key, and a yes, and each lives in one place. Code: `flow_sdk/core/webapp/`, routes
`flow_sdk/server/routes/pages.py`, browser `ts_sdk/src/apps/page-*.ts`, screen `ui/src/components/page-allow/`.

| Question | Answer | Where |
|---|---|---|
| Which app is it? | the `WebApp` row | `nano.py` for one file; `webapp.json` for a folder |
| May this opening call Flowpad? | its **state key** | `page_key.py` |
| Did the person let it in? | `page_allowed` in the app's record | `page_access.py`, `record.py` |

All of it is for a local install. The hub and a hub-assigned box ask for no key.

## A page that is one file: the nano-app

A nano-app is a `WebApp` whose whole app is one `.html` file: `page` is the file, and there is no folder (`asset_ref` is
empty). It is in no asset list and has no setup, port or start, so bringing it up does nothing. An address that names it
by its id is its file's. What the file says about itself is its manifest,
`<script type="application/json" id="nano-app">` (`NanoAppSpec`).

- **The row is made when it is needed**, never by a scan: a page with a manifest is opened, or a plain page is let in
  for good. A file that is gone takes its row and its yes with it.
- **The id is in the manifest** (`id`, a v4). Flowpad writes it when it creates or saves the app, never when it opens or
  receives one. Copies of one id are one app; the row keeps the first file that is still there.
- **The id is a name, never the proof.** Anyone can write one, so it names no other row and proves no yes.
- **`kind` says what an app is for, never that it is one file.** The manifest may say it, with the words `webapp.json`
  uses (`application.web.conversation`, `application.web.viewer` …); left out, it is `application.web`.
- **A page in a folder app's folder is that app** (`folder_app_of`, the innermost one), and makes no row of its own.

Its slots, its value and how to write one: the `flow-js` skill, "Nano-app".

## The state key

The key is a random string the local server mints, mapped to a `PageState` (`context`, `grant`). Every `/api` call and
WebSocket of a page carries it: `X-Flowpad-State`, or `?state=` in an address; `stateKey` in a dock address,
`__FLOWPAD_STATE_KEY__` in a served page. A refused call says why in the page (`X-Flowpad-Gate:
state=missing|unknown`). `sdk.htmlPage()` answers what the key names: `{context, params, process}`.

| Key | `grant` | Who gives it | Names |
|---|---|---|---|
| Flowpad's own | `app` | the server at startup; every navigation inside the app carries it | nothing |
| a shown page's | `page` | an agent that shows a page (`with_state_key`, `core/navigate.py`) | `context.process`, and `context.app` for an `app.html` with its value beside it |
| a message's app | `page` | the app shell asks for it (`POST /api/v1/nano-app/key`): one message, one key | `context.message` |
| a page let in by the card | `page` | `POST /api/v1/page-access/open` | `context.webapp`, or `context.page` for a plain file |
| a page on another port | `approved` | `POST /api/v1/page-access/wait`, after the person's yes | `context.webapp`: the app whose port it is, or the row that keeps its folder's yes |

- Keys are kept across a restart (`page_states.json` in the instance's folder), except `approved` ones.
- A nano-app reads its value and what it saved through its key (`GET` / `POST /api/v1/nano-app/data`), so the same file
  works in a message, a tab and a plain browser (`file://…/app.html?state=<key>&api=<backend>`).
- What a [conversation app](snippets/conversation-apps.md) saves goes the same way. It is locked and holds no key, so
  Flowpad's window saves for it and names the conversation and the app; a page's key may not (403).
- An app view keeps the key it was opened with for its life, and that key goes to no other page (`use-view-key.ts`).

## The person's yes

`page_allowed` (`PageAllowedSpec`: `at`, `content`, `origin`) is in the app's record on this machine, beside
`commands_allowed` ([webapp-lifecycle](webapp-lifecycle.md)). It is never in the file, in git or in a share. Only
Flowpad's own window writes it (`page_access.may_decide`): not the page that asks, not one that was let in, not the CLI
and not an agent.

| Page | Asked | How long a yes lasts |
|---|---|---|
| a file opened inside Flowpad, or shown by an agent | no: it opens with a key | |
| a file a link from outside names | in its place (`PageAllowGate`) | **Allow**: this opening. **Always allow this page**: until the file's content changes; the same content again is allowed again |
| the same, for a file in a folder app's folder | in its place, and the card names the app | **Always allow "<app>"**: until it is removed. It is the app's one yes, for all its pages and for its port |
| a localhost address an agent shows (`flow show url`) | no: it opens with a key | |
| a page on a port that is an app's | in its tab (`PageAccessCard`), and in App access | until it is removed |
| a page on a port no app owns | the same, and the question names the folder | until it is removed: it is the yes of the folder its server runs from, on any port |
| the same, from a folder too wide to say who runs there | the same | until Flowpad restarts |

**Who is on a port** (`_who_on`): the app whose folder every program listening there runs inside, and in no other app's
inside that one; else the one folder they all run from. It is checked against the live process, so another program that
takes the port over is not let in: the old key ends on its first call and the new page asks for itself. One that only
stopped keeps its key, since the page in the tab is still its own.

**A folder that is no app** gets a `WebApp` row with the first yes, never with the question. The row only keeps that yes:
`served_from` is the folder, it has no `asset_ref`, so it is in no list of apps and in no search, and owns no file there; a
page of one file in that folder still asks for itself. A folder that is gone takes its row and its yes with it. One that
becomes an app hands its yes to the app, and any answer about the app ends the folder's row, so a yes that was taken back
cannot return through it. Another folder, one inside it too, asks for itself.

**Too wide** (`_too_wide`): the folder is or holds the person's home, a workspace, the temp folder or a whole project,
where programs of many kinds run. The same goes for a program that cannot be read. How long a yes lasts is the server's to
say (`PageAccessRequest.lasts`: `restart`, `change`, `removed`); the tab, the notification and the table only word it.

**Remove access**, in App access, takes back the yes and ends the page's keys, open sockets and answers still
streaming. It counts as a reject. It stops a page that behaves, not one that already took something.

## A page Flowpad did not open asks

1. Its first refused call asks, once per load (`askForAccess`), and it says nothing until Flowpad answered: one that was
   let in before gets its key at once.
2. Its one message in the **App access** conversation says so, on this computer only; its arrival is the notification,
   which takes the answer: **Approve** and **Reject**.
   A tab of Flowpad that shows the page asks right there.
3. After a yes the page opens its own address again, unchanged, with its key. After a no its banner says so, and
   **Request again** asks once more.

**App access** (`conversation_channel.APP_ACCESS`) is a channel of one conversation with one message per page, updated in
place (`FlowMessage.value`, kind `page.access_request`). It opens on its table (`conversation-app-access`,
[conversation apps](snippets/conversation-apps.md)): every page that asked since Flowpad started and everything let in for
good. The messages are the history; who has access is only what the server holds.

| Rule | Why |
|---|---|
| Who asks is the browser's `Origin` header: `localhost` or `127.0.0.1`, on a port that is not Flowpad's | a website, a sandboxed frame (`null`) and Flowpad's own pages cannot ask. The body's content type proves nothing: `JsonBodyRelabelMiddleware` accepts any |
| The page holds a ticket, the window a request id | the ticket collects the key, only for the origin that asked; the id only decides |
| One open request per origin, open for 10 minutes; 20 over all origins | a script that asks in a loop writes one message |
| After a reject only the button asks again; three rejects end it until Flowpad restarts | |
| The table has buttons only for what the server lists (`GET /api/v1/page-access`), and is Flowpad's own app | an old or made-up message offers nothing |
| A yes counts once the question was on screen for a second, in a window the person was in for a second (`focused-for.ts`) | a press aimed at something else cannot land on it |
