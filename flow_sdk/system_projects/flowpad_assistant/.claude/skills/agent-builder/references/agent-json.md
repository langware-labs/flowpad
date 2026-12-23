---
id: 96c0ed52-60d5-451f-a9c0-efcca574ae53
---
# `agent.json` — the agent's definition

An agent is a folder: `<scope>/agentic-assets/agent/<name>/` holding `agent.json`,
`system_prompt.md` (the prompt body) and optionally an avatar image. The folder name
IS the agent's name — there is no `name` key to keep in sync. `<scope>` is the
project folder for a project's agent, or the user's home for one that follows them
everywhere.

Every key is optional; write only the ones the agent needs. Leave out `id`, `type` and
`name`: indexing mints the id into the file (one minter, so ids stay valid), and the
folder is the name. The schema is
`AgentSpec` in `flow_sdk/schema/data_spec/agent_spec.py` — read it when a field
below is not enough.


## FlowCall integration

For callable work, distinguish the agent definition from the reusable FlowCall block and its ReturnedValue answer. Use the [FlowCall block recipe](../../../../docs/Getting%20Started/FlowCall.md) to connect declared input/output and composition; retain the agent’s existing prompt, deployment and permission rules.

## Fields

"Enforced" means the launch actually applies it. A **declared** field is saved and
shown on the agent's card but reaches nothing, so never rely on it for a boundary —
put the boundary in the prompt (and `permission_mode`) instead.

| Field | What it does | Enforced | Kind |
| --- | --- | --- | --- |
| `title` | Display name on the card and in chat | yes | all |
| `description` | One line on the card: what the agent is for | yes | all |
| `avatar` | An emoji or an image file name in the folder | yes | all |
| `color` | Avatar background, a hex from the palette | yes | all |
| `worker_type` | `claude`, `codex` or `copilot` — set it here, or in the app under **Settings › Harness** (`references/screens.md` → *Change its worker*) | yes | all |
| `model` | `sm` / `md` / `lg`, or a concrete model id | yes | all |
| `provider` | Whose models it runs on: `anthropic`, `openai`, `openrouter` or `vertex`. The worker must be able to call it. Leave it out for whatever pays on that machine | yes | all |
| `enforced` | Which of `worker_type`, `model` and `provider` whoever runs it cannot change (`["model"]`), a deployment included. A field left out of the list is a recommendation | yes | all |
| `permission_mode` | Leave it out. A chat worker runs headless: anything but the default (`bypassPermissions`) denies every tool call, `flow show` included, because nobody can approve it | yes | all |
| `effort` | Reasoning effort for the worker | yes | all |
| `enabled` | `false` refuses every launch — a kill switch | yes | all |
| `mcp_servers` | MCP servers to attach, copied into the agent's folder at launch | yes | all |
| `additional_dirs` | Extra folders the worker may read (`--add-dir`) | yes | all |
| `load_flowpad_assistant` | Give the worker the Flowpad Assistant's skills | yes | all |
| `assistant_skills` | Which of those skills it gets, by folder name (`["web-app-builder", "web-tester"]`). Leave it out for all of them | yes | all |
| `cli_options` | Vendor CLI keys passed through as-is | yes | all |
| `intro` | Welcome text shown at the top of the chat — **the model never sees it** | yes | chat |
| `intro_translations` | `intro` in other languages, keyed by locale code (`he`, `ar`, `en-US`); the chat shows the active locale's entry, else `intro` | yes | chat |
| `starter_prompts` | Two or three ready first messages (`["Where is my order 4471?"]`), offered on its page to try it and in an empty chat's display; a press sends the text | yes | chat |
| `auto_launch` | Start this agent when its project is opened (once per project, per machine) | yes | chat |
| `auto_launch_prompt` | The first user message, sent on the user's behalf at auto-launch | yes | chat |
| `chief_of_staff` | The agent delegates long work to `subagents` through the task ledger | yes | chat |
| `reply_mode` | Whether a turn's closing text goes back to the person: `never`, `always`, or `auto` (only while no person attends the conversation). Unset: the channel's default (a help desk: `auto`), else `always` | yes | chat |
| `vibe_only` | Its sessions stay in Vibe: no tab strip, no switch to Chat or Terminal | yes | chat |
| `subagents` | Names of the SubAgents a chief of staff may hand work to | yes | chat |
| `input` | The shape the caller must pass in (a shape form, below) | yes | typed |
| `output` | The shape the agent must write back (a shape form, below) | yes | typed |
| `phone` | The agent's own phone number, for its WhatsApp channel | declared | deployed |
| `dependencies` | What it needs, by name — never values: a credential (`{"credential": "jira"}`), a connection (`{"connection": {"provider": "github", "scopes": ["repo"]}}`), a command-line tool (`{"kind": "tool", "match": "gcloud"}`). A credential that is a read-only cloud key may carry `"hub_made": true`: the hub then creates it at Launch (30-day, read-only, for the hub's own team only — anyone else pastes or uploads a key of their own cloud) and the deploy dialog asks for nothing | yes | deployed |
| `machine_size` | `sm` / `md` / `lg` — sizes a hub cloud machine; a local launch ignores it | yes | deployed |
| `max_turns` | Turn cap | declared | — |
| `tools` | Allowed tools | declared | — |
| `disallowed_tools` | Tool patterns the worker can never run (`Bash(git push:*)`, `Edit`) — enforced by Claude (`--disallowedTools`) even with permissions bypassed; other workers ignore it | yes | claude |
| `skills` | Skills to load | declared | — |

## Minimal definition

```json
{
  "title": "Study buddy",
  "description": "Guides a student through the exercise with hints, never answers.",
  "avatar": "🧑‍🏫",
  "worker_type": "claude",
  "model": "md",
  "intro": "Hi, I'm your study buddy. Ask me anything about the exercise.",
  "auto_launch": true,
  "auto_launch_prompt": "Hi, I'm starting the exercise. Open it for me please."
}
```

## Shape forms (`input` / `output`)

`input` and `output` each hold a schema, written as a shape form. A shape form is one of:
a primitive (`"string"`, `"int"`, `"float"`, `"bool"`, `"binary"`) or the name of a
registered kind, an object `{field: shape}`, or a list `[shape]`. You can also write
three extras: `"?shape"` (the value may be missing), `"enum:a|b"` (one of these strings)
and `{"*": shape}` (a map from any key to that shape). What the caller passes and what
the agent writes back are values of that schema. The full grammar, kind names and
namespaces, and how to check a value: the **data-management** skill's
`references/shape-forms.md`. A reusable shape (one several agents share) is a kind of its
own, defined with that skill's `schema` mode and named here.

```json
{
  "input":  { "city": "string", "days": "int" },
  "output": { "summary": "string", "temperatures": ["float"] }
}
```

## Places

A deployment places the agent's whole PROJECT on a machine, with one main agent answering
there. Per-deployment launch overrides (`worker_type`, `model`, `permission_mode`, `effort`,
`mcp_servers`) live on the deployment row, never in agent.json; the project's `flow.json`
may recommend the main agent (`"mainAgent": "<agent name>"`).
