---
id: 8f5e35ec-b890-4752-b7c7-6404d7be8a87
---
# Conversation apps — a conversation shown through an app

A conversation app is one `.html` file that works with the conversation it is shown beside. It hears the messages and
answers with **data**: a widget for each slot, and messages to fold. Flowpad checks that data, draws the buttons and the
fold line, and does what a button names. The app draws only its own views.

A **slot** is a place on the screen. A **widget** is the piece of the app shown in it: buttons (data, drawn by Flowpad),
a view (the app itself, in its own locked frame), or both.

| slot | where | buttons | view |
|---|---|---|---|
| `toolbar` | above the messages | yes | |
| `actions[messageId]` | under one message | yes | yes, the newest five |
| `panel` | a tab beside the chat | | yes |
| `page` | in place of the chat | | yes |
| `notification` | the notice that a message arrived | yes, and a line of text | yes |

```text
Shipped apps       automations · channel actions · monitoring · diagnosis · IT · app access
Conversation app   messages in → a widget for each slot out, and fold         ts_sdk/src/apps/conversation-app.ts
Nano-app           one .html file, slots, a locked frame, events in and out   ts_sdk/src/apps/nano-core.ts
```

Each layer knows only the one below it (`ui/tests/unit/nano-layers.test.ts`).

## Write one

This file is run as written by `ui/tests/unit/conversation-app-screen.test.tsx`.

```html
<!doctype html>
<html>
  <head><title>Questions</title></head>
  <body>
    <main class="app"></main>
    <script type="module">
      import { conversationApp, h } from '/sdk/flowpad-sdk.js';
      const app = await conversationApp.start();
      let open = [];
      app.onMessages(({ all }) => {
        open = all.filter((m) => !m.mine && m.text.endsWith('?'));
        document.querySelector('.app').replaceChildren(
          ...open.map((m) => h('section', { class: 'card' }, h('p', {}, m.text), h('span', { class: 'muted small' }, m.sender_name))));
        app.show({
          toolbar: open.length ? [{ id: 'later', label: 'Answer later' }] : [],
          panel: open.length ? { title: 'Questions', badge: open.length } : null,
        });
      });
      app.onAction(() => app.proposeReply(`I will answer your ${open.length} questions today.`));
    </script>
  </body>
</html>
```

| `app` | what it is |
|---|---|
| `onMessages(({conversation, all, changed, removed, current}) => …)` | everything loaded at once, then every change. `current` is the message the person clicked, else the newest |
| `show({toolbar, actions, panel, page, notification, fold})` | what to show from now on; it replaces what was shown before |
| `onAction(({id, messageId, text}) => …)` | a button was pressed. What the handler throws is said beside the button |
| `proposeReply(text)` | puts an answer before the person; only their own Send sends it |
| `act(name, args)` | asks Flowpad for something by name; it refuses what this app may not do |
| `text(words, values)` | the app's own words in the person's language, `{name}` filled from `values` |
| `save(data)` / `saved` | kept for the next visit to this conversation, on this computer: every window and browser has the same, and the last save stays. 5 MB at most. On the hub it stays in the browser |
| `openPage()` | the app in place of the chat: its `<main data-slot="page">` |

**The app decides, slot by slot**, from the conversation and the current message, and leaves out what has nothing to
say: no `panel`, no tab; no `page: true`, no Open for its full page. A button whose work is done says so instead of
going away: `{ id: 'resolve', label: 'Resolve', done: { label: 'Resolved', at: iso } }` is drawn as "✓ Resolved · 5m ago"
and takes no press. Flowpad draws what is left after its own check (`shown.ts`).

**What a message is about, as data.** `message.value` is `{ kind, value }`, or null; `kind` says what `value` is
(`monitoring.issue`, `it.reply`, `page.access_request`, a kind of your own). Flowpad only passes it on, so a new kind
needs no change in Flowpad. On the server it is `FlowMessage.value`, a value of any registered kind that only this machine
writes: a message somebody sends you can bring none. A value kept in the message's file (`card.value.json`) is read when
you ask for it: `await app.act('message.value', { message: message.id })`.

```js
const lead = message.value?.kind === 'acme.lead' ? message.value.value : null;
```

**A view under a message.** A list of buttons is short for `{ buttons: [...] }`; `{ buttons, view: true }` also draws the
app under that message: its `<template data-slot="block">`, else its page, as tall as what is in it. There
`current` is that message.

```js
app.show({ actions: { [message.id]: { buttons: [{ id: 'fix', label: 'Fix' }], view: true } } });
```

**In the notice of an arrival.** The notice appears at once, and what the app puts there joins it. The app is handed the
message that arrived, alone, as `current`. Its view is `<template data-slot="notification">`, else the `block`.

```js
app.onMessages(({ current }) => app.show({
  notification: current && { text: 'Asked by Dana', buttons: [{ id: 'yes', label: 'Yes', icon_name: 'check', tone: 'good' }] },
}));
```

With something to press the notice stays 10 seconds, else 6. The time stands still under the pointer, while a press runs
and while a question is open. A button takes a press once it was in view, in one place, for a second. An app opens its
page or a message from there only after one of its buttons was pressed. The banner outside Flowpad has no buttons.

`h(tag, attributes, ...children)` builds elements, and what people wrote goes in as text; `humanizeSeconds(200)` says
`3m 20s`. The look (`.card`, `.row`,
`.chip`, `.muted` …) is `ui/src/components/conversation-app/app-look.css`, given to every conversation app.

## Which app a conversation is shown through

In this order: the kind the hub stamped (Monitoring, IT), the app its channel comes with, a request for help in it, the
app **this computer** chose, then the app the conversation needs. The app of a channel (`ChannelSpec.app`) is a web app in
the channel's own folder (`data_driver/<name>/agentic-assets/webapp/<app>/`), so sharing the channel brings it along;
a channel with actions and no app of its own gets the channel-actions app.

A channel whose app is what the person came for says `opens_on_app`: its conversation opens on the app's full page, and
the messages are one click away. An address that names a message, a thread or `?app=chat` opens on the messages.

What this computer chooses:

```python
await conversation.set_app(web_app)   # None: shown plainly again
```

```js
await conversation.setApp(webApp);
```

`web_app` is a `micro_app` whose page is a conversation app: a folder with `webapp.json`, or one `.html` file with a
nano-app manifest, whose row is `(await nano.app_at(path))[0]` (`flow_sdk/core/webapp/nano.py`). The choice is private: it is never sent.

What the conversation needs is said to everyone in it, with the asset exchange (`asset-exchange.md`):

```python
await conversation.assets.need(web_app)
conversation.required_app   # on each computer: its name, and `local`, the web app it is here ('' until installed)
```

Until it is installed the conversation is a plain one, with the line that says how to get it. The conversation's icon
(in its row, tab and breadcrumb) is the app's. An app somebody only shared into the conversation is a thing in it, and never
decides what draws your screen.

Pinned by `tests/unit/test_conversation_app.py` and `tests/unit/test_required_app.py`.

## What an app may do

- **It runs locked.** Scripts and nothing else: no key, no Flowpad API, no request, image, font, form, frame, popup or
  navigation. An app that fails says so in its tab, and the conversation goes on as a plain one.
- **Any app** may read a message's value (`message.value`), show a message (`message.show`), and put one of the
  channel's own actions (`act: { name: 'channel.act', args: { action } }`) on its toolbar or in the notice of an
  arrival. The channel's own label and question are drawn, so a button cannot lie about what it does.
- **An app that comes with Flowpad** may also name what `ui/src/components/conversation-app/shipped-actions.ts` holds
  (`issue.set_status`, `it.enable_and_run` …). Each runs the SDK function the screen always ran.
- **Fold hides nothing.** Flowpad draws the line and opens it in place. What you wrote, private messages, approvals and
  questions never fold, and unread counts and search do not change.

Not covered by the locked page: the browser may still look up a host name an app mentions (`preconnect`).

## Ship one with Flowpad

A folder `flowpad_assistant/agentic-assets/webapp/conversation-<name>/` with `index.html` and `webapp.json`
(`"kind": "application.web.conversation"`). The UI bundles it, so the desktop and the hub show the same file. Its words
go in `shipped-words.ts`, what it does in `shipped-actions.ts`, and what chooses it is a channel's `app` or
`APP_OF_KIND` (`shipped.ts`). Then add it to `ui/tests/unit/shipped-conversation-apps.test.tsx`: `conformsAsConversationApp`
is what every app must pass.

Help desk, remote control and what needs your consent (invitations, sealed values, live sessions) are built in, not
apps. App access is the one app that takes consent: it is Flowpad's own file, chosen by a channel only Flowpad writes to,
and Flowpad checks each answer again ([webapp-pages](../webapp-pages.md)).
