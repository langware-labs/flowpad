---
id: 8f5e35ec-b890-4752-b7c7-6404d7be8a87
---
# Conversation apps — a conversation shown through an app

A conversation app is one `.html` file that works with the conversation it is shown beside. It hears the messages and
answers with **data**: buttons, a panel, a page, messages to fold. Flowpad checks that data, draws the buttons and the
fold line, and does what a button names. The app draws only its own panel and page.

```text
Shipped apps       automations · channel actions · monitoring · diagnosis · IT
Conversation app   messages in → toolbar, buttons, panel, page, fold out      ts_sdk/src/apps/conversation-app.ts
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
| `onMessages(({conversation, all, changed, removed}) => …)` | everything loaded at once, then every change |
| `show({toolbar, actions, panel, fold})` | what to show from now on; it replaces what was shown before |
| `onAction(({id, messageId, text}) => …)` | a button was pressed. What the handler throws is said beside the button |
| `proposeReply(text)` | puts an answer before the person; only their own Send sends it |
| `act(name, args)` | asks Flowpad for something by name; it refuses what this app may not do |
| `text(words, values)` | the app's own words in the person's language, `{name}` filled from `values` |
| `save(data)` / `saved` | kept for the next visit to this conversation, on this computer |
| `openPage()` | the app in place of the chat: its `<main data-slot="page">` |

`h(tag, attributes, ...children)` builds elements, and what people wrote goes in as text; `humanizeSeconds(200)` says
`3m 20s`. The look (`.card`, `.row`,
`.chip`, `.muted` …) is `ui/src/components/conversation-app/app-look.css`, given to every conversation app.

## Which app a conversation is shown through

In this order: the kind the hub stamped (Monitoring, IT), the app its channel declares (`ChannelSpec.app`; a channel
with actions gets the channel-actions app), a request for help in it, then the app **this computer** chose:

```python
await conversation.set_app(web_app)   # None: shown plainly again
```

```js
await conversation.setApp(webApp);
```

`web_app` is a `micro_app` whose page is a conversation app. The choice is private: it is never sent. An app somebody
shared into the conversation is only a thing in it, and never decides what draws your screen.

Pinned by `tests/unit/test_conversation_app.py`.

## What an app may do

- **It runs locked.** Scripts and nothing else: no key, no Flowpad API, no request, image, font, form, frame, popup or
  navigation. An app that fails says so in its tab, and the conversation goes on as a plain one.
- **Any app** may read a message's value (`message.value`), show a message (`message.show`), and put one of the
  channel's own actions on its toolbar (`act: { name: 'channel.act', args: { action } }`). The channel's own label and
  question are drawn, so a button cannot lie about what it does.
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

Help desk, remote control and what needs your consent (invitations, sealed values, live sessions, page access) are
built in, not apps.
