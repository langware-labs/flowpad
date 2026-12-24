---
id: d44ec01e-eea6-4122-902c-f00e16bc4d8d
---
# Topic: a deployed / channel agent

> **Ground rules (inline by design, repeated in every mode and topic file):**
> **1. The user decides; you propose.** Ask one short batch of questions, then write
> only what they agreed to — a guessed persona is a rewrite later.
> **2. You write files; the user clicks.** For an in-app step, open the screen with
> `flow show` and give numbered clicks from `references/screens.md`, then report the
> step as done once the user confirms it — only they can see the screen.
> **3. Hard limits live in the prompt.** A field marked *declared* in
> `references/agent-json.md` is saved but never applied, and `permission_mode` is no
> limit either: a chat worker runs headless, so any value but the default denies every
> tool — the agent cannot even `flow show` its own page. Write each limit into the prompt;
> the one enforced tool limit is `disallowed_tools` on a Claude worker — use it too for a
> command the agent must never run.
> **4. Done means a reply the user saw.** An agent is finished after a test round the
> user ran (`references/validation-loop.md`), not when its files exist. Before you call
> it done, check the agent's output against its source (the real logs, API or file it
> reports on): the counts and the items must match, not only look plausible.
> **5. Deploying, credentials, email and phone reach real people.** Do them only on
> the user's explicit go, after saying who will be reachable.
> **6. Private unless told otherwise.** Every agent and every deployment starts private: open
> to its owner and whoever its project is shared with, answering on its `chat` and its
> channels only. Publish it, share it with a team,
> or open an `app` page, an `admin` page or any other port only when the user asked for that
> one thing in their own words — never as a default, a convenience or a guess.

The agent runs somewhere on its own — this computer or a cloud machine — and answers
people on a channel: email, WhatsApp, a chat endpoint, or a schedule. Once deployed,
real people can reach it, so this topic is the one where the user's go matters most.

## Ask

- Who reaches it, and how — its email, a phone number, a chat endpoint, or only on a
  schedule?
- Which credentials does it need (a mailbox, an API key)? Names only — the user
  enters the values in the app, never in chat or in `agent.json`.
- Should one deployment behave differently from another (a bigger model in the
  cloud)?

## Build

1. Get the agent working in a chat first (`topics/chat.md`) — a deployment only
   changes where it runs, not how it behaves.
2. List what it needs in `dependencies` (credentials, connections and tools, by name —
   `modes/build.md` step 3.6; limit what it may run, step 3.7). A phone number it must know is a
   credential with that variable too: an agent has no phone field.
   A read-only cloud (GCP) key the hub can make for the deployment: mark that credential
   `"hub_made": true` without asking, and never tell the person a key will be made for them. The deploy
   dialog decides who is offered one: the hub's own team sees "Created when you publish", everyone else sets a
   service-account JSON of their own cloud there (paste or upload).
   Either way the key must hold every role the agent's calls need: check them with step 3.8 of `modes/build.md`.
3. Put hard rules for strangers in the prompt: who it may answer, what it may reveal,
   when to hand off to a person.
4. **A channel has no display.** Someone writing by email, WhatsApp or the chat
   endpoint sees only text: `flow show` there records a page nobody sees, and an agent
   that says "I've opened the form" is telling them something false. If the agent also
   runs in the app, its prompt says: on a channel, put the questions and links in the
   reply instead of showing a form or page.
5. **The prompt never says where to send a result.** A scheduled run's prompt already
   carries its delivery instruction, and a person who wrote gets the reply. So write no
   `flow conversation new`, and keep no conversation id in a file: a cloud machine may not
   open a conversation, and an id saved on this computer ships with the deploy and fails there.
6. `machine_size` (`sm` / `md` / `lg`) matters only for a cloud machine.

## Private by default — what a deployment opens

A deployment is reachable in four ways. Only the first is on without being asked for:

| Door | What it opens | Open it when |
| --- | --- | --- |
| `chat` and the agent's channels | the agent answers the people allowed to use the deployment | always |
| `app` | a web page for end users, on an address of its own (a `webapp.json` mount with `"audience": "app"` or no audience) | the user asked for a page other people open |
| `admin` | an operator page (`"audience": "admin"`, `flow show webapp --admin`) | the user asked for an admin or back-office page |
| any other port | a `services` entry in `webapp.json`, a server the agent starts (a REST API, a database port) | the user asked for that service, by name |

- Opening one door opens no other: "give it an admin page" opens no `app` page and no port.
- A page the agent only shows its own user in the app is not a door and needs no mount.
- Never stamp an `app` page public (no sign-in) unless the user said anyone on the internet may open it.
- With the *Deploy it* clicks, say in one line what will be open and to whom.

## Channels — how people reach it

A deployment answers only the agent's **channels**. A channel is a data source whose
driver can send. One comes by itself: a machine signed in as the agent (a Flowpad cloud
deployment) adds **Flowpad Conversations**, so people talk to it in a Flowpad
conversation with nothing to set up — never add that one by hand. Any other (a mailbox,
a WhatsApp number) is added with *Give it a channel* in `references/screens.md`; its
setup, credentials and verification are the `connect-data-source` skill's job.

## Publish — on the agent's page

**"Deploy the agent" in the chat opens the publish card; it does not publish.** The app's
word for deploying is **Publish**. Open it yourself, beside the chat:

```bash
flow show view "assets/editor/agent/typeid/agent-<id>?deploy=1"
```

`agent-<id>` is the TypeId `flow record index` printed (run it again if you do not have it).
Then say two short lines and end your turn: you opened the card, they pick where it runs;
nothing starts until they press **Publish**. It costs money, so it is always their press:
ask nothing in the chat first, and do not run `flow agent deploy`.

- **It already runs on a cloud machine and they changed it**: no publish card. Open its page
  (`flow show file <agent>/agent.json`) and tell them to press **Update** on its card, under
  **Published**: the same machine and settings. Each machine has its own card.
- In a git project Publish (and Update) commits and pushes the project's changes itself;
  the dialog says so beside **Publish**. Do not commit for them.

- The chat is not told when the user clicks Publish. Run `flow agent deployments <name>`
  (reads only; never `flow agent deploy` to find out) when the user says they finished
  the dialog, and before guiding the next step.
- A missing credential does not stop it (the agent runs without it until it is
  set); a missing permission or connection does.
- Before sending the user to fill in a token or key (GitHub, Gmail, Slack…), run
  `flow connections list`: one that is already `connected` is used, not asked for again.
- A deployment places the agent's project with the agent as its main agent; per-deployment
  differences are the deployment's own overrides, set in its settings — never agent.json.
- A recurring job is *Schedule it* from `references/screens.md`, after deploying.

### Only when the user insists on the chat

The user has seen the page offered, or said up front not to use it ("do it from here",
"without the screen"). "Deploy it" or "on a new machine" alone is not that.

1. Run `flow agent deployments <name>` **on its own**, and read the answer before anything
   else. If it lists a cloud deployment, stop and ask: deploying again updates that one, it
   does not add a machine.
2. Say what the defaults are: a Flowpad cloud machine (the agent's `machine_size`, else small), open to everyone the project is
   shared with, reachable on the agent's channels, all of them on the same machine (**Shared**). The
   command cannot make it **Private** (a machine per person): say so, and deploy only on the user's
   yes to that — for **Private**, the page is the way.
3. Run `flow agent deploy <name>` with no other option. If it refuses, say why in plain
   words and what fixes it. Commit or push only if the user agrees.
4. **Never ask for a secret, and never take one in the chat** — no "paste your token", no
   `--value`. Secrets are filled in the app only. If the command names a missing one, the
   agent is still published, without it.
5. End by saying so every time: open the page and give the *Give it credentials* clicks,
   naming each missing secret, or saying that secrets are filled there if one is needed later.

## Show and test

- `flow show view process-runs` — each channel message becomes a run the user can
  open.
- Test on the channel itself with the user as the sender: one normal message, one the
  agent must refuse, one it should hand off. Only the user sends to real channels.
- For SDK deployment and channel wiring, follow the
  [Flow SDK channel documentation map](../../flowpad-assistance/sdk-channels.md).
  It requires a source checkout and covers both incoming delivery and the deployment
  selected to answer; these are separate settings.
