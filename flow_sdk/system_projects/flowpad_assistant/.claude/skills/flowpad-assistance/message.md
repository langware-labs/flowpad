---
id: 848f6599-1d14-4999-9fff-4b40359eb22b
---

# Action: message

Two halves: **read** (below) and **send** (further down). Triggered for reading by
"X sent me a message", "what did Y send me", "check my messages from Z", "did anyone
message me about …". **A message the user says they received is a Flowpad conversation
message — never go to Slack, Gmail or another connector unless the user names it.**

## Read — Step 0: check cloud login

```bash
flow conversation list | python3 -c "import json,sys; d=json.load(sys.stdin); print('auth_required', d['auth_required'], 'hub_reachable', d['hub_reachable'])"
```

Inbound messages only reach the local DB while the backend is cloud-logged-in and the
hub websocket is connected. If `auth_required` is `true`, **stop**: tell the user that
messages cannot be checked while logged out and ask them to sign in (Flowpad UI cloud
sign-in, or `flow auth login`). Do not conclude "nothing was sent" from an empty result
while logged out — the message may simply not have been fetched yet.

## Read — Step 1: find the conversation

You are often handed one already (`conversation/<uuid>` or `conversation-<uuid>`; every
`flow conversation` verb takes either form or the bare uuid). Otherwise list them and pick
by participant name / email / title:

```bash
flow conversation list        # id, title, members, message_count
```

Do not `Read` the conversation's records folder: it holds pointers only, never message text.

## Read — Step 2: read it

```bash
flow conversation show <conversation> --last 30     # full messages, oldest first
flow conversation show <conversation> --since 2026-10-01T00:00:00Z
flow conversation show <conversation> --json         # structured, for filtering
```

Each message prints `── <ts> · <sender> (you|them) · <read|unread|delivery> · msg <id>`,
then its **full** text, then one `📎` line per attachment with its local path, or
`(not on this machine — body not downloaded)`. "What did X send me" = the newest `(them)`
messages from X. (`flow conversation summary` is the one-line-per-message skim, cut to 80
chars — don't answer from it.)

**Threads.** A conversation can hold several threads (an email thread, a Slack thread, a reply
chain in Flowpad's own chat). The header lists them (`🧵 <title> · N messages · thread <id>`),
every message in one carries `🧵 <title>`, and a reply shows `reply to <msg-id>` (the quote).
Read one thread with:

```bash
flow conversation show <conversation> --thread <thread-id | any message id in it>
```

## Read — Step 3: open one message and its attachments

```bash
flow conversation message <message-id>
```

Prints the message, its attachments and the files of its downloaded body
(`…/records_data/flow_message/<id>/unpacked/`). Most inbound messages carry their payload as
an attachment (`claude_session-<uuid>`, `prompt-<uuid>`, a file) with empty text — `Read` the
paths it lists. A `.jsonl` transcript is Claude Code session format: print the
`type == "user"` text turns for the questions asked and the `type == "assistant"` text blocks
for the conclusions. If it says the body is not downloaded, report that (logged out, or the
hub is still uploading) — do not guess the content.

---

# Send

Send a message — optionally with file attachments, entity references, or a runnable prompt —
into a Flowpad conversation, on behalf of the user. Triggered by "send X to my conversation
with Y", "attach this doc to the Z conversation", "message Y the report", "send them a prompt
to run".

Write the text with the `message-formatter` skill before any send below (title = the subject in
a few words; the text never repeats it).

A channel the user names ("a Slack message", "email", "WhatsApp") is the `channels` skill, not this file.
Add `--on-reply` only when the user asked to be told the answer, to act on it or to follow up (the
"Waiting" rules of your instructions); asked only to send: send, report and stop.

**Use the CLI first:** `flow conversation send <conv-id> "<text>"` takes `--file <path>` (repeat
for several files — a report, a `git bundle`), `--prompt`, `--session`, `--reply-to`, `--form` and
`--on-reply`, in any combination. `flow conversation attach <conv-id> <entity-TypeId> "<text>"`
references an entity. The `curl` steps below are for what the CLI does not cover
(`asset_references` beside files, `prompt_files`, `thread_root_id`) — the same `add_message`
endpoint the UI uses.

**A task for the person ("message X and open a task for them"):** add `--task "<task title>"` to
`flow conversation send` or `flow conversation new`. The task goes to the person the message goes
to, the message carries it, and the conversation becomes the task's conversation; the message text
is the task's description. The person needs no email: a conversation's member is known by their hub
user id. With several people in the conversation, name the owner: `--task-owner <name, email or user id>`. The answer carries `task_id`. Never `flow task create` for a
person: that one hands work to an agent.

## Step 0 — resolve the backend port

The backend is instance-scoped. Read the port from the instance's `server.json`:

```bash
PORT=$(python3 -c "import json,os,pathlib; inst=os.environ.get('FLOW_INSTANCE','prod'); print(json.load(open(pathlib.Path.home()/'.flow'/'instances'/inst/'server.json'))['port'])")
BASE="http://localhost:$PORT/api/v1"
GATE="X-Cookie-Gate: $(flow auth get-cookie-gate 2>/dev/null)"   # the backend refuses requests without its token
```

If `server.json` is missing, that instance's backend is not running — stop and tell the user.

## Step 1 — find the conversation

1. **The conversation this session was started from** (named in your launch prompt or the user's first
   message: a help request, a ticket, a message you were asked to answer). An answer, status or fix about it
   goes THERE, as a reply to the message that raised it. `flow conversation new` from such a session is refused
   (`ATTACHED`) and names this conversation; `--force` only when the user asked for a new one.
   **A help-desk ticket is the one place its work happens.** This session is the user's own room: think and
   decide here, and write in the ticket only what the user tells you to. Everything then goes through the
   ticket: the customer is answered in it (`flow conversation send <ticket> …`), a live session is opened in it, and
   the team is updated on its team side, which the customer never sees (`flow conversation team <ticket> "<text>"`
   opens it and answers its id; once it is open, `flow conversation send <team id> …`). `send`, `attach` and
   `live-session` anywhere else are refused (`ATTACHED`); `--force` only when the user asked for that conversation.
2. A conversation the user named, or one they opened about the same subject in this session.
3. Otherwise `flow conversation list`, and pick by participants and title: just you and that person, about
   this subject. A group, or one about something else, is not a match — everyone in it would read it. Never pick
   one only because it is the most recent; several plausible → list them and ask.
4. None → `flow contacts find <name>`, then `flow conversation new <email|user_id> "<text>" --title "<subject>"`;
   not in the address book → ask the user for the email.

Take a `--reply-to` id from `flow conversation show <id>`; never type a message id from memory.

## Step 2 — check cloud login (sends require it)

```bash
curl -s -H "$GATE" --max-time 15 "$BASE/cloud/status" | python3 -c "import json,sys; d=json.load(sys.stdin)['data']; print(d.get('logged_in'), d.get('hub_ws_status'))"
```

If `logged_in` is not `True`, stop and ask the user to sign in (Flowpad UI cloud sign-in, or
`flow auth login`). Do not retry until they confirm. (A backend restart loses cloud login —
this is the most common failure.)

## Step 3 — send

One endpoint carries every kind of send; pick the payload keys for what you are attaching:

| Key | Carries | Notes |
| --- | --- | --- |
| `message` (alias `text`) | the text body | required unless a prompt / file / asset is attached |
| `files` | an on-disk file, uploaded | repeatable, one field per file |
| `asset_references` | a Flowpad entity, referenced not uploaded | its TypeId, e.g. `markdown-<uuid>` |
| `prompt_text` | a runnable prompt for the recipient | rides inline on the message as a `prompt` attachment — never saved to the library or the project |
| `prompt_files` | prompt bodies read from files | text rides inline like `prompt_text`; images stay raw files |
| `reply_to_id` | the message this answers | quotes it and joins the thread rooted at it; must be a message of this conversation |
| `thread_root_id` | a message whose thread to write into | joins that thread without quoting; ignored when `reply_to_id` is set |

Text-only replies have a CLI form: `flow conversation send <conversation> "<text>" --reply-to <msg-id>`.
A runnable prompt has one too: `flow conversation send <conversation> "<what they read>" --prompt "<what they run>" [--session <live-session-id>]`.

**Never create a `Prompt` to send it.** A library `Prompt` is a file under the project's
`agentic-assets/prompt/` — private chat text one `git add` away from a push. Send the text
inline (`--prompt` / `prompt_text`). `flow conversation attach <conv> prompt-<uuid>` is only for
sharing a prompt the user already keeps in their library.
On a channel conversation (email, Slack, WhatsApp …) `send` is refused and names the command that
reaches the person: `flow conversation reply <conversation> "<text>" --reply-to <msg-id>`.

Multipart when the send uploads files:

```bash
curl -s -H "$GATE" --max-time 15 -X POST "$BASE/graph/conversation/<CONV_ID>/add_message" \
  -F 'message=<short intro text for the recipient>' \
  -F "files=@/abs/path/to/doc.md" \
  # repeat -F "files=@..." per extra file
  # entity reference instead of a file:  -F 'asset_references=markdown-<uuid>'
```

A JSON body is accepted for everything that is not a file upload, and is the right shape for
long multi-line text — quoting a prompt through repeated `-F` flags is where these sends break:

```bash
curl -s -H "$GATE" --max-time 180 -X POST "$BASE/graph/conversation/<CONV_ID>/add_message" \
  -H 'Content-Type: application/json' --data @payload.json
# payload.json: {"text": "<what the human reads>", "prompt_text": "<what they run>"}
```

Keep the split honest when the user asks for a message *with* a prompt: `text` is the part the
recipient reads, `prompt_text` is the part they execute. Putting run instructions in `text`
gives them nothing to run; putting the explanation in `prompt_text` buries it in an attachment.

Expect `{"status": "SUCCESS"}`. `"Cloud login required to send messages"` → back to Step 2.
The attachment bundle (`body.flowmsg`) is built and uploaded to the hub in a background task —
no extra call needed. Allow a generous client timeout: packing a bundle or summarizing an
attached transcript happens inside this one call and can take a minute.

## Step 4 — verify (always)

The success response carries `flow_message_id` (or `id`) and the `attachment` list — read the
new message id straight off it. It also carries `delivery_status`, and on a healthy send that
value is usually still `created`: the hub push and its confirmation land a second or two after
the response returns. **Never report a send as failed on the response's `delivery_status`** —
re-read the row (below) and let it settle to `sent`.

Fall back to walking the conversation when the response is missing the id, then confirm the
attachment and upload state on the row itself:

```bash
curl -s -H "$GATE" --max-time 15 "$BASE/graph/conversation/<CONV_ID>" | python3 -c "
import json,sys
d=json.load(sys.stdin)['data']
ids=d.get('message_ids') or []
ids=json.loads(ids) if isinstance(ids,str) else ids
print(ids[-1]['typeid'])
"
# then, with FM_ID = uuid part of that typeid:
curl -s -H "$GATE" --max-time 15 "$BASE/graph/flow_message/<FM_ID>" | python3 -c "
import json,sys
d=json.load(sys.stdin)['data']
print('delivery_status:', d.get('delivery_status'), '| body_status:', d.get('body_status'))
print([(a.get('attachment_type'), a.get('data')) for a in d.get('attachment') or []])
"
```

Done when `delivery_status` is `sent` (the hub accepted it) **and** the body has settled:
`body_status` is `ready` for a send that carries a bundle, or `na` when nothing rides one
(text-only, or inline-only attachments). Then check the attachment list matches what you sent —
`('file', 'data/<your-filename>')` for an upload, `('prompt', '<the prompt text>')` for a prompt.
Report the message id and what the recipient can now do with it (download, run the prompt).
If `delivery_status` stays `created` or `body_status` stays `uploading`, report that honestly —
do not mark the send verified.

## An asset for the people in it

"Give Dana the release-notes skill", "this conversation needs that agent", "ask who has the app": not an attachment.
Everyone then sees one line for the asset — who needs it, who has it, Install:

```bash
flow conversation asset share   <conversation> skill-<uuid>     # give it, with what it needs to work
flow conversation asset need    <conversation> agent-<uuid>     # the conversation needs it
flow conversation asset list    <conversation>                  # each asset named here, and its state on this machine
flow conversation asset request <conversation> <typeid from list>   # ask everyone; installs by itself once shared
```

`--text "<words>"` says it as the user's own message too. `install` and `remove` act on this machine: only when the
user asks.

## A task in the conversation

A conversation can hold tasks (a help request, a task made from a message). **A message changes a task only
when its own command says so**: a plain reply, even "fixed", is a note and moves nothing, and closing the chat
does not close its task. Say it in the send, for one task, by its id:

```bash
flow conversation send <conversation> "<text>" --task-id <task id> --outcome <waiting | open | in_progress | done | canceled>
flow conversation send <conversation> "<text>" --task-id <task id> --hand-to <name | email | user id>
```

The outcome words:

- `waiting`: you asked a question or said it is fixed: the person who asked for the task acts next
- `open`: back to the person responsible for it
- `in_progress`: the person responsible is working on it
- `done`: finished: nobody acts next
- `canceled`: no longer needed

- `--hand-to` gives the task to a person in the conversation: they become responsible and it is open for them.
  A task you made for yourself ("Task it") has nobody else on it, so it cannot `waiting`: hand it to the person
  who must act, or finish it.
- **Read the answer.** Every send answers `open_tasks`: the conversation's open tasks as they are now, each with
  its `id`, `status`, `assignee` and `acts_next`; `flow conversation show` lists the same under "Open tasks".
  That is where a task id comes from, and how you see what is still open. Before you say the work is finished,
  no task of yours there is still open on you. `flow task list` is the agents' ledger: it never lists these.
- A refusal (`nothing sent: …`) sent nothing and changed nothing: do what it says.
- No message of your own to send: `flow task status <word> <task id>` sets the same thing; Flowpad says it
  in the task's conversation in one line ("<title> · Status: In progress").
- **Changing the task itself** (asked to "update the task"): `flow task edit <task id> --title "<new title>"`
  and/or `--description "<markdown>"` (`--description -` reads stdin). It reaches the other person and is
  said in the conversation ("<title> · Description updated"). **Never edit a shared task's `task.md` and
  re-index it**: that change stays on this machine, tells nobody, and the next sync puts the old status back.
- Ending a conversation: `flow conversation close <id> ["last words"]` hangs up a call, closes a help-desk ticket,
  and marks a channel's chat (WhatsApp, email …) ended until somebody writes again. It refuses Flowpad's own chats:
  a task there is closed by its id. `flow conversation solved` is a help-desk ticket's only.

## Error map

| Symptom | Meaning | Do |
| --- | --- | --- |
| `Cloud login required to send messages` | backend not cloud-logged-in (e.g. after restart) | Step 2: ask user to sign in, then retry |
| `Conversation not found: <id>` | wrong id / wrong instance | re-run Step 1; confirm `FLOW_INSTANCE` |
| connection refused on `$BASE` | backend down | tell the user; do not start servers yourself |
| `message, prompt, files, or asset_references required` | empty send | provide at least one of `message`/`text`, `files`, `asset_references`, `prompt_text` |
| `ATTACHED` | this session works in another conversation | send there (the error names it); `--force` only when the user asked for the other conversation |
| `not sent: this conversation is on <channel>` | `send` does not reach a channel's person | use the command the error names (`flow conversation reply …`) |
| any other failure | — | a `flow conversation` or `flow channels` command fails: tell the user its error as it is, and stop. Do only what the error says or what the user then asks, never another conversation, channel or command to get around it |
