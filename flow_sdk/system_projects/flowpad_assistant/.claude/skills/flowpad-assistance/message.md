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

**Use the CLI first:** `flow conversation send <conv-id> "<text>"` takes `--file <path>` (repeat
for several files — a report, a `git bundle`), `--prompt`, `--session`, `--reply-to`, `--form` and
`--on-reply`, in any combination. `flow conversation attach <conv-id> <entity-TypeId> "<text>"`
references an entity. The `curl` steps below are for what the CLI does not cover
(`asset_references` beside files, `prompt_files`, `thread_root_id`) — the same `add_message`
endpoint the UI uses.

**A task for the person ("message X and open a task for them"):** add `--task "<task title>"` to
`flow conversation send` or `flow conversation new`. The task goes to the person the message goes
to, the message carries it, and the conversation becomes the task's conversation; the message text
is the task's description. With several people in the conversation, name the owner:
`--task-owner <email or name>`. The answer carries `task_id`. Never `flow task create` for a
person: that one hands work to an agent.

## Step 0 — resolve the backend port

The backend is instance-scoped. Read the port from the instance's `server.json`:

```bash
PORT=$(python3 -c "import json,os,pathlib; inst=os.environ.get('FLOW_INSTANCE','prod'); print(json.load(open(pathlib.Path.home()/'.flow'/'instances'/inst/'server.json'))['port'])")
BASE="http://localhost:$PORT/api/v1"
GATE="X-Cookie-Gate: $(flow auth get-cookie-gate 2>/dev/null)"   # the backend refuses requests without its token
```

If `server.json` is missing, that instance's backend is not running — stop and tell the user.

## Step 1 — resolve the conversation id

If the user gave an explicit conversation id (or a `conversation-<uuid>` TypeId), use it.
Otherwise resolve by participant or title from the local conversation list:

```bash
curl -s -H "$GATE" --max-time 15 "$BASE/graph/conversation" | python3 -c "
import json,sys
needle = 'NEEDLE'.lower()   # participant email/name fragment or title fragment
for c in json.load(sys.stdin)['data']:
    parts = c.get('members') or []
    hay = ' '.join([c.get('title') or ''] + [p.get('email','')+' '+p.get('name','') for p in parts]).lower()
    if needle in hay:
        print(c['id'], '|', c.get('title'), '|', c.get('updated_date'), '|', [p.get('email') for p in parts])
"
```

- "my latest conversation with Y" → among the matches, pick the **max `updated_date`**.
- Multiple plausible matches with similar recency → list them and ask the user; do not guess.
- A reply to a message the user received, or a follow-up on it, goes in that message's own conversation (`--reply-to <msg-id>`), whatever its title. Only an explicit request from the user starts a new conversation for it.
- For a message that answers nothing: a group conversation, or one about another subject, is not a match: everyone in it would read the message.
- No match → never post into another conversation: `flow contacts find <name>`, then `flow conversation new <email|user_id> "<text>" --title "<subject>"` starts one; not in the address book → ask the user for the email.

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
On a source channel (email, Slack, WhatsApp …) answer through the channel instead:
`flow conversation reply <conversation> "<text>" --reply-to <msg-id>`.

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

## Error map

| Symptom | Meaning | Do |
| --- | --- | --- |
| `Cloud login required to send messages` | backend not cloud-logged-in (e.g. after restart) | Step 2: ask user to sign in, then retry |
| `Conversation not found: <id>` | wrong id / wrong instance | re-run Step 1; confirm `FLOW_INSTANCE` |
| connection refused on `$BASE` | backend down | tell the user; do not start servers yourself |
| `message, prompt, files, or asset_references required` | empty send | provide at least one of `message`/`text`, `files`, `asset_references`, `prompt_text` |

