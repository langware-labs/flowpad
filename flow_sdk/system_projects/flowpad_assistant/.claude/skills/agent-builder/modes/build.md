---
id: 9075033e-47fb-48df-99dc-e7c157767b7e
---
# Mode: build — a new agent, with the user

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


## FlowCall integration

For callable work, distinguish the agent definition from the reusable FlowCall block and its ReturnedValue answer. Use the [FlowCall block recipe](../../../../docs/Getting%20Started/FlowCall.md) to connect declared input/output and composition; retain the agent’s existing prompt, deployment and permission rules.

## 1. Interview — one batch, then wait

Send these together, in plain words, and **end your turn there** — write no file until
the user answers. A detailed request does not skip this step: for each question the
request already answers, state the answer you took from it as an assumption to confirm,
and offer a sensible default for the rest, so the user can reply "yes" to most of it.
Building before they confirm is how a persona or a limit gets guessed wrong.

1. **The job** — what is the one thing this agent does? What is it *not* for?
2. **Who uses it** — expertise or age, language, how it should address them.
3. **Material** — which files, folders or pages does it need to know about?
4. **Hard limits** — what must it never do, even when asked?
5. **How it starts** — someone chats with it; it sits beside a page; code calls it;
   or it runs on its own (a channel or a schedule).
6. **Where its files are kept** — this project (default) or everywhere the user works.
7. **Which worker runs it** — default to the worker running this chat (`flow context`
   names the current process; its worker is the one the user can run today). A
   worker the user has no quota or login for makes an agent that cannot start; the
   user can switch it later with *Change its worker* in `references/screens.md`.

Do not ask which machine it will run on (this computer or a cloud one): the user picks
that on the deploy screen, and step 3.5 makes the agent work on either.

**An address the agent writes to** (reports, alerts, hand-off): the one the user stated;
otherwise the user signed into the app — `flow status`, first line
`Flowpad hub: signed in (<email>)`. Never take it from anywhere else (git config, a file,
a memory, the worker's own account). Not signed in: ask. Show the address you took as an
assumption to confirm.

Before sending it, list the agents that already exist (`agentic-assets/agent/*/` in
the project and in the user's home). When one already does this job, make the first
question "improve `<name>`, or build a new agent beside it?" — improving goes to
`modes/improve.md`; never rename or rewrite an existing agent on your own.

## 2. Pick the kind

Match the answer to question 5 against the *Kinds* table in `SKILL.md` and load every
topic file that applies — chat first. Read each topic's own *Ask* list and add any
question the first batch did not cover.

## 3. Write the files

1. Folder: `<scope>/agentic-assets/agent/<name>/` — `<name>` lowercase, digits, `-`
   and `_`; it becomes the agent's address.
2. `agent.json` from `references/agent-json.md` — only the fields this agent needs;
   never `id`, `type` or `name` (indexing mints the id, the folder is the name).
   For an agent people chat with, write two or three `starter_prompts`: real first messages
   its users would send, in the agent's language. Its page offers them as ready messages to try.
3. `system_prompt.md` from `references/prompt-skeleton.md`, in the agent's language.
4. Show the user the prompt's core rule and style section before going on; those two
   are where their intent most often differs from your draft.
5. **The agent may run anywhere** — this computer, a Flowpad cloud machine, or any
   machine joined with `flow connect`, on any operating system. In every file you wrote
   for it: paths relative to the project folder, never this computer's (`/Users/…`,
   `/home/…`, `C:\…`); no OS-only command (`brew`, `apt`, `winget`) and no tool taken
   as installed — say what is needed and let the agent check the system it is on and
   install accordingly; scripts in Python, not shell. Then search those files for this
   computer's paths and fix what you find.
6. **Tools it needs** — a cloud machine lacks many (`gcloud` for one). Before you index,
   list every program the agent runs: each command in the prompt and in its scripts
   (`subprocess` calls too), `flow` aside. Every one on the list that has a shipped op is
   declared, even when this computer already has it. Prefer a Python
   library or the vendor's web API over a command-line tool. A tool Flowpad ships an op
   for (`flow op list`, names ending `-on-path`) is declared in `agent.json`:
   `"dependencies": {"gcloud": {"kind": "tool", "match": "gcloud"}}` (the op's name without
   `-on-path`). A cloud machine installs it when it starts; on the user's own machine
   nothing is installed without them — it is a step of the project's setup, and the prompt
   says to ask them to run that setup. A tool with no shipped op cannot be installed this way:
   tell the user, and do not write an install command into the agent.
7. **A tool that reaches an outside service** (a cloud console, a database, a store),
   with a key or without one: list the commands that change, delete or send in
   `disallowed_tools` (`"Bash(gcloud * delete*)"`) and in the prompt. When there is a
   key, ask the user for a read-only one. Say plainly that command patterns narrow what
   the agent runs but are not a wall: the key's own permissions are.
8. **Permissions the key must hold.** For every outside service the agent reads, list each
   call it makes and the permission (role) that call needs (logs and metrics are separate
   from the resource itself). Then run each call once with the real key and compare its result
   with the source. A denied call, or a result smaller than the source shows, means a permission
   is missing: stop and tell the user what is missing and why. Never carry on with a partial
   result. The agent's own prompt and script must also report any call that was denied or
   partial, instead of showing the rest as the whole picture. The key's role is the user's to
   change, so write the grant to a script file in your scratchpad, show what it grants, and end
   the message with one line `! bash <script>` naming what you wait for. Never run it
   yourself, and never print the key.

## 4. Make it visible

```bash
flow record index <abs-agent-folder>/agent.json --types agent    # prints the agent's TypeId
```

Today a new agent folder is not picked up until it is indexed — without this the
agent does not appear on the project home and cannot be launched. Keep the TypeId it
prints.

## 5. Show it

`flow show file <abs-agent-folder>/agent.json`, then walk the user through
*See and edit the agent* in `references/screens.md`. Then apply each loaded topic
file's *Build* and *Show and test* sections — the agent's page is already open.

## 6. Validate together

End the build turn by handing the user the round-1 test script from
`references/validation-loop.md` — not by announcing the agent is done. Then run the loop
with them until a full round comes back clean. Only then report what the agent does,
where its files are, and which clicks the user still owns (credentials, channels).

**Name the next step both times** — under the test script, and in that final report:
trying it, then deploying. In the user's language: "Try it first, in the chat on its page. It
runs on this computer. Happy with it? Press Deploy, or ask me to deploy it." When they ask,
follow *Deploy* in `topics/deployed.md`. An agent only the user chats with here can skip it.
