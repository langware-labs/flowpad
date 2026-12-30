---
id: 96d65f94-d9b2-4104-92e6-c306db206dee
---

# Agent deployment — snippets

An `Agent` is the definition (`agent.json` and its folder). A `Deployment` places its whole
PROJECT on a machine, with one optional **main agent** (`main_agent_id`) answering every call
there. The two verbs that start a session (`run`, `use`) go through a deployment, and by default
the project's one local deployment — the seam for choosing another is `deployment=`.

    Project.deploy(actor, provider=..., main_agent=...)   the deployment API (cloud: DEPLOYMENT_STEPS)
    Agent.deploy("local")  -> Deployment        shortcut: its project's local one, the agent as main
    Deployment.launch(...) -> PromptResult      executor: the AgenticProcess

The project recommends its main agent in git (`flow.json` `"mainAgent": "<name>"`); a new deployment
copies it and may name another — stored on the row, never in git, with the agent's launch overrides
(`main_agent_overrides`; a cloud deployment's are changed on the hub, which hands them to its machine). What a deployment places is its PARENT (a project), and what it serves is its
endpoints' `subkind` (`system`, `admin`, `app`, `agent`, `service` — `service-endpoints.md`). The machine it runs on
is a `ComputeNode` (a box): this computer hosts many deployments, a cloud box one. `identity` says who
the box logs in as for it: `agent` (the main agent's own identity, shared by its boxes), `deployment` (an
identity of this placement alone), `user` (its owner) or `none`. A box signed in as an identity has a
principal but no user: `get_principal()` / `currentPrincipal` name it, `get_user()` / `currentUser` are empty.

A deployment is also where the agent ANSWERS. A running local deployment **is a process on this
machine running the agent loop** (`python -m flow_sdk.builtin.agent_loop`, §7): plain SDK code in the
same instance, pulling from the channels it answers and replying on them — its `chat` endpoint
(`service-endpoints.md` §6) is one more channel. A source's `answer_place` names the deployment that
answers it; with none set, each running deployment holding the source may answer. Incoming webhook routing is separate: see
[channel webhook routing](channel-webhook-routing.md). Every turn goes through one
turn engine (`flow_sdk/builtin/agent_serve.py`): one process per conversation, one turn at a time, a
redelivered message answered from its record. The app only keeps those processes running.

§1, §3, §4, §6 and §7 are run as written by `tests/unit/test_agent_deployment_snippets.py`;
the contract is pinned by `tests/unit/agent/test_agent_deployment_contract.py` (placement) and
`tests/unit/agent/test_agent_run_dispatch.py` (routing). The spawn itself needs
a real CLI and is the `tests/long_tests/test_process_mcp_multi_vendor.py` leg.

## 1. Place the agent

```python
from flow_sdk.builtin.agent import Agent

agent = Agent(
    name="researcher",
    model="sm",
    system_prompt="You research; you do not summarize.",
    project_id=PROJECT,                        # a deployment places a project
)
await agent.save()

here = await agent.deploy("local")             # the project's ONE local deployment, the agent as main
again = await agent.deploy("local")
assert again.id == here.id                     # converges by lookup, never a derived id

assert here.element_type == "project"          # what it places is its parent: the project
assert here.main_agent_id == str(agent.typeid)
assert here.identity == "agent"                # a box with a main agent logs in as it
assert here.target.provider == "local"
assert here.is_local                           # an id comparison, not a provider test
```

A cloud deployment is the project's (`Project.deploy`, §5); the hub's row is adopted here at
its id. A project may be deployed any number of times; `agent.deployments()` lists those whose
main agent it is.

```python
from flow_sdk.builtin.deployment import Deployment

there = Deployment(                            # what the hub's plan adopts here (§5)
    name="researcher (e2b)",
    parent_type_id=f"project-{PROJECT}",
    main_agent_id=str(agent.typeid),
    target={"provider": "e2b", "scope": "machine"},
    environment="production",                  # where §5's deploy goes: one environment per agent
)
await there.save()
assert there.id != here.id
assert {d.id for d in await agent.deployments()} == {here.id, there.id}

assert there.compute_node_id is None           # a cloud row with no node is unaddressable
assert there.is_local is False                 # ...and never claims to be here
```

## 2. Start a session on a placement

```python
from flow_sdk.builtin.agentic_process import AgenticProcess

answer = await agent.launch("Find three sources on X.", wait=True)   # local by default
answer = await agent.launch("...", deployment=here, wait=True)       # the same, explicit
proc = await AgenticProcess.get_by_typeid(answer.executor)           # the process, when you need it
```

`launch` is `create_process` + save + first turn, routed through
`dispatch_agent_run`: `agent.run.requested` / `started` / `failed` fire
addressed to the placement's node. It answers a `PromptResult` like every other
call (call-returns): without `wait`, OK means the turn was accepted; with it,
the run's own verdict. A placement that is not on this machine is **not run
here** — an answer, not an exception:

```python
answer = await agent.launch("...", deployment=there)
answer.exit_code                               # ExitCode.NOT_APPLICABLE — "deployed on compute node …"
answer.ran                                     # False — nothing ran here
```

A disabled agent answers `REFUSED`, a turn already in flight `NOT_YET` with
`busy`.

`use` opens the interactive shape — visible, `process_type=chat`, stream-json,
no first turn — keyed to the agent through `target_typeid_str`:

```python
session = await agent.use()                    # acts in the agent's own project
session = await agent.use(project_id=OTHER_PROJECT)   # acts in another project's checkout;
                                               # its own folder rides along as context
```

An agent shows in `OTHER_PROJECT` when its project is one of `OTHER_PROJECT`'s dependencies
(`flow.json`); opened there, it runs in `OTHER_PROJECT`'s folder, its own folder is mounted
and named in its instructions — see [project dependencies](project-dependencies.md) §5.

The primitive under both is the placement's own verb — not saved, not started:

```python
draft = await here.create_process("", pty_mode=False)
draft.cli_config                               # the agent's options, md5'd into last_started_hash
draft.context_data["instructions"]             # the system prompt travels here, never in cli_config
```

## 3. Read a placement

```python
from flow_sdk.builtin.deployment import Deployment

d = await Deployment.find_existing(f"project-{PROJECT}", "local")
await d.main_agent()                           # its main Agent, or None
d.compute_node_id                              # the machine, for a node-backed provider
await d.endpoints()                            # where it is reached: one ServiceEndpoint per service (service-endpoints.md)
await d.health()                               # as healthy as its least healthy service (their last checks)
await d.runs(limit=10)                         # its processes, newest first
```

`runs()` bounds and orders in the query — a long-lived placement would
otherwise hydrate everything it ever produced to hand back ten.

## 4. Stop it, keep the row

```python
paused = await here.pause()                    # on this computer: its process stops, the row stays
assert paused and not here.serving
await here.resume()                            # the app starts its process again
```

Terminate is a pause, not a delete: the row carries the placement's cost and
activity observations. On this computer a pause stops the deployment's process (§7),
never the machine; a cloud row pauses its machine, and a `remote` one is paused by the
hub and comes back down the bridge — nothing is written locally in that case.

## 5. A machine of its own

Live it needs a hub login and publishes through git; `tests/unit/test_agent_deployment_snippets.py` runs
this fence as written with the hub's three legs (publish, plan the placement, deploy) answered by a double.

```python
import flow_sdk
from flow_sdk.activity import Activity
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.user import User

await flow_sdk.auth.login()
agent = await Agent.by_name("researcher")
project = await Project.get_by_id(agent.project_id)
actor = (await User.get_local()).typeid        # the caller
receipt = await project.deploy(actor, provider="e2b", main_agent=agent)   # publishes through git first
deploy = Activity.get(receipt["activity"]["path"], receipt["activity"]["subject_entity"])
await deploy.wait_released()                   # the machine starts after the answer: a script waits for it
```

Deliberately no node and no principal: "were either passable from here they
would be passable from anywhere." The answer comes once the placement is planned
and ready: where the project's `deploy` activity reports, and the placement's id.
The hub then mints the ComputeNode, provisions the Identity and logs the box in
as the agent, and the row is adopted **at the hub's id**
(`Deployment.adopt_from_hub`) — never re-minted; the activity says when the
machine is up. The machine step runs in this process after the answer, so a script
that exits right after `project.deploy` cuts it off: wait for the activity to
end (`wait_released`), then read its state (`deploy.spec().state`). A missing secret does not refuse the deploy — the readiness
step warns (`Secret <name> missing`); `use_mine(deployment_id)` copies this
computer's values and the hub places them on the machine when it starts or when
they are re-placed. Live only.

### Updating a running deployment

**Update** (or `flow agent deploy` again) sends the new version to the machine beside the one that runs; the request is
answered then, not once the new version runs. It is in two places:

- **On the deployment's row in a Deployments list, and on the agent's own page** when the agent runs on one cloud
  machine (with several, that button opens the list): one press, shown only when this computer has something newer. It
  waits only for the answer being given.
- **In the deployment's Settings, under Version**: **Publish and update** when this computer has something the machine
  does not run, else **Update**, which says so when there is nothing new. **Update now** is a choice there.

**Changes not committed.** In a git project, a deploy or an update asked with `commit_changes` (the app always
asks, and says so beside the button) commits everything git lists as changed, never a `.env`, and pushes it first. When the push fails nothing is deployed,
and the reason git gave is the answer.

1. The machine keeps it under `versions/<project id>/v<N>/` (the newest five stay; `core/compute/project_versions.py`).
2. It waits until the agent was quiet for 10 minutes; a cloud machine that went to sleep (after a few idle minutes)
   counts as quiet. With **Update now** (checked in Settings; always on for the one-press Update), it waits only for the answer being given; when
   there is nothing else to send it runs the version that waits, even when a newer one was published since.
3. The agent stands by: what arrives meanwhile is answered after. The machine checks that the deployment works, switches
   the project's files, checks again, and the deployer agent judges the two (`builtin/deployment_check.py`).
4. A version that does not work is undone: the previous one runs again, and the outcome is told in the deployment's
   upgrade conversation, whose message notifies the person who asked (**Upgrade history** on the deployment's page
   opens it). Ongoing conversations follow the new definition, on the worker they started with.

Files the agent wrote that git does not track are never part of a version. Where the new version has a file of its own at
such a path, the agent's is kept and put back when the version before it runs again.

A placement has a credential **environment**. A deploy that names none (`flow agent deploy` without
`--environment`) takes the deploy dialog's default — `staging` when this instance is signed in to a staging
hub, else `production` (`cloud_deploy.default_cloud_environment`) — so it continues the placement the dialog
made. When several running placements of the agent match, the deploy is refused (409
`several_placements`) and lists them: name one (`flow agent deploy --deployment <id>`, or Update on its row). A deploy to another environment makes a second placement beside it; a conversation adds the placement that
answers it, so the two never compete.

**Shared or Private** is chosen when a deployment is made: in the publish dialog, or with
`flow agent deploy <agent> --mode shared|private`. Shared: one machine answers everyone. Private: each person gets a
machine of their own, on a budget of their own; a deploy that names no budget gives each one the dialog's default,
from the first budget you may allocate from. Without `--mode` a new deployment is Shared and one that exists keeps its
mode; naming the other mode makes a second deployment beside it. A deployment says which it is on its card, in the
project's list and on its page, and `flow agent deployments` prints it as `mode`.

A credential requirement marked `hub_made` (a read-only cloud key) is not typed: the hub makes it at Launch
(read-only; **Renew** makes a new one) and stores it on the deployment under the credential variable
the agent declares for it — `GCP_MONITOR_SA_KEY` when it declares none, or more than one.
The key reads the hub's own cloud, so the hub makes it only for a user verified in its `gcp_monitor_email_domains`
(30 days). Anyone else sets a read-only service-account key of their own cloud on that row — pasted, or uploaded
as its JSON file.

## 6. Serve it your way — you pick the channels and the routing

A running local deployment (§7) answers every channel the agent owns, each message in its own
conversation. When you want to choose — only some channels, a second agent for some messages, one
session per customer rather than per chat — run the loop yourself over the same pieces:

```python
from flow_sdk.blocks import StreamInbox, workflow
from flow_sdk.blocks.merge import listen
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_serve import TurnEngine, answer

support = await Agent.by_name("support-bot")
billing = await Agent.by_name("billing-bot")

# 1. The channels: the agent's own, by kind
whatsapp = await support.channel("whatsapp")
telegram = await support.channel("telegram")

# 2. The routing: which agent, and which session (= process), answers
desk    = TurnEngine(support, await support.deploy("local"))
finance = TurnEngine(billing, await billing.deploy("local"))

def route(m):
    if "invoice" in m.body.lower():
        return finance, f"customer/{m.author_external_id}"   # one billing session per customer
    return desk, None                                         # None: the chat's own conversation

# 3. The loop
async with workflow("acme-support"):                          # names the durable cursor
    async for m in listen(StreamInbox.of(whatsapp), StreamInbox.of(telegram)):
        engine, session = route(m)
        await answer(engine, m, session=session)              # gates → turn → reply on m's channel
```

- **`support.channel(kind)`** is the agent's one channel of that kind. It raises when there is
  none, or more than one; then pick from `await support.channels()` yourself.
- **A session is a process.** `TurnEngine` keeps one process per session string on its
  placement and finds it again after a restart, so no routing table lives in your script.
  `answer(engine, m, process=p)` runs the turn on a live process you already hold instead.
- **The routing is yours; the gates are not.** `answer` still drops the agent's own echoes,
  senders the source does not admit, empty and quiet messages (a help desk marks the agent's own team-side writes
  quiet), and leaves a `replies_explicitly` channel to reply by itself. Whether a finished turn's text is SENT is the
  agent's `reply_mode` (`never | auto | always`, else the channel's default: a help desk says `auto`), decided after
  the turn, right before the send: `auto` and `always` send it while no person has picked the conversation up
  (`MessageSource.attended`, read live). Where the channel says the agent is switched off
  (`MessageSource.silenced`: a help desk ticket whose assistant is disabled) no turn runs at all. A channel that tracks
  attendance also counts an agent's turns there while no person attends and holds the message at
  `UNATTENDED_TURN_CAP` (10) instead of running it. A message it does not answer is acked; a turn
  the process refused is not.
- **`workflow(name)` is the cursor.** A restart resumes after the last acked message; without it
  the position lives only as long as the loop.
- **One loop per channel.** A running local deployment of the agent also answers these channels —
  point each source's `answer_place` at the deployment this loop runs as, or don't also run the agent
  here, or two replies go out.

- **A steer is one more turn.** `flow agent steer <agent> <ticket id> "<text>"` asks the hub, which queues it for the
  agent; the agent's serve loop pulls it (`agent_steer.pull`) and runs an admin-authored turn in the ticket's session.
  No route on a machine takes a steer. The hub records a status (`ran | busy | failed | capped`) and never the agent's
  words; the turn's text follows the reply mode like any other. A desk's customer text is quoted under a runtime header,
  an admin's is not, so the customer cannot write one.

## 7. Run it on this computer — a process per deployment

The **This computer** switch on the project's Deployments page is `run_locally()`: the project's ONE local deployment with the agent as main, as its own
process. It answers every channel that names no place (and those that name it). Running it again —
after a pause — starts the same deployment, never a second. It gets its `chat` endpoint — an HTTP
message channel (`subkind` `agent`) — at launch.
The agent is the project's recommendation, else its only one; with several and no recommendation the switch
asks. It is on only while an agent is placed here: the row a web app makes has none, and answers nobody.

```python
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.service_endpoint import ServiceEndpoint

agent = await Agent.by_name("researcher")
here = await agent.run_locally()                # a process on this computer running the agent loop
again = await agent.run_locally()               # the same deployment — one per project here
assert again.id == here.id and here.serving

chat = await ServiceEndpoint.find_existing(str(here.typeid), "chat")
assert chat.backend.type == "channel"           # POST v1/chat/completions → a message → its loop answers
assert chat.subkind == "agent"                  # what it is for: talking to the agent
```

Each deployment runs its own Python file — `~/.flow/instances/<instance>/deployments/<id>.py`, typed as
`python <file> <id>` into the deployment's terminal (a PTY the page shows live, under its thread). The
file is a code snippet: the agent loop itself, shown and editable, its imports and the line that runs
it folded away. A new deployment's file is the stock loop, `flow_sdk/builtin/deployment_loop.py`:

```python
async def answer_every_message(engine, channels, bound, every=None):
    async with workflow(consumer_of(engine.deployment)):  # this deployment's durable position
        async for page in pages(*(StreamInbox.of(c) for c in channels), poll_every=every, poll=False):
            if stopping():
                continue  # paused mid-page: left unacked, handed over again next time
            for message in page:
                if is_history(message, bound[page.source_id]):   # there before the agent took the channel
                    console.info("· %s  written before the channel was bound: history, not answered", page.source_id)
                    await skip_message(message)
                    continue
                await answer(engine, message)                    # gates → turn → reply on its channel
            await page.ack()
```

and the file ends with `main("<id>", loop=answer_every_message)` (`agent_loop.main`): the deployment's
lock (a second copy leaves at once), its console lines on the terminal, and the loop started again
whenever the channels it answers change. Edit the loop and press Restart; the app types the command
again in the same terminal. The app adopts a running loop after its own restart (the lock says who
runs), starts it again if it dies (a Ctrl-C counts), and stops it when the deployment stops serving or
the agent is switched off. `run_locally(snippet=path)` runs that file instead. Proven by
`tests/long_tests/test_local_deployment_process.py` (two agents' deployments, two terminals, each
answering its own chat) and live in a browser by `tests/e2e/deployment_process_validate.cjs`.

## 8. Your own machine

A deployment can go on a machine you enrolled (`flow connect`) instead of one the hub makes:

```bash
uv tool install flowpad && flow connect        # on that machine: shows a code you approve in the app
```

Then deploy naming it: `POST /project/<id>/deploy {node_id, main_agent_id, identity}`. A node is only ever
*named*: the hub accepts it for a machine you own, and a private agent is refused. A redeploy continues the placement already on that machine.

An agent already running elsewhere is **moved**, once you confirm it (`{confirm_move: true}`; the deploy dialogs
ask, and so does `flow agent deploy` in a terminal, else pass `--move`): the same deployment, with its schedules, stored values and conversations, is set up on the new
machine, and the old one is cleaned only once the new one runs. A failed move leaves it where it was. What lived on
the old machine itself (its run history) does not move.

Moved to your own machine while its public link or invite codes are open, whoever has one enters that machine. So you say
what becomes of them: `{move_sharing: "keep"}` (the same link and codes go on) or `"close"` (they stop working). The
dialog asks; a request that says nothing is refused (409 `sharing_open`). People added by name always come along.

The app does not offer to share an agent on your own machine: its card has no **Share**. While someone is in, the
deployment's page has **People**, which only closes: turn the link and codes off, revoke a code, remove a person.

That machine is yours, so nothing is installed on it unasked. It refuses the deployment (409), saying what to do,
while the agent's worker CLI is missing or signed out, or a `tool` requirement Flowpad can install is not
there. The own-machine dialog then offers **Install it there**: on the owner's click the machine installs
what it lacks that Flowpad can install — git, the worker's CLI, the declared tools
(`POST deployment/<id>/install_on_machine {node_id, install}` → the machine's `install-missing`,
`agent_places.install_missing`) — tells the hub when it ends, and the dialog redeploys. (`flow project setup`
on the machine does the same by hand.) A machine the hub makes installs the declared tools itself before the
agent answers. What is still missing either way is on the deployment (`tool_problems`, which the hub reads from
the machine on its health sweep, so every computer sees it), and its chat reads
`failing` until the tool is there.

Deleting the deployment leaves the machine standing. The hub wipes the values it placed and calls
`POST /deployment/<id>/unadopt` on it — the inverse of `adopt`: the agent's process stops, the sources the
machine made for it by itself are removed (its chat, its conversations; never one you added), and the row goes.
A machine that is off is asked again when it next attaches.

## 9. Schedules, and who gets the result

A deployed agent schedules itself (`flow agent schedule`, listed by `flow agent schedules`, cancelled by
`flow agent unschedule`); those run on Flowpad cloud, whose clock wakes a paused machine. `--deliver-to` names
who gets each run's result and is never written into the project's files. The rules are in
[automations](../automations.md) "An agent's schedules, and who gets the result".

## From TypeScript and HTTP

| verb | TS (`ts_sdk/src/entities/agent.ts`) | HTTP |
| --- | --- | --- |
| run once | `agent.run(prompt)` → `{process_id, deployment_id, compute_node_id}` | `POST /agent/<id>/run {prompt}` |
| open a session | `agent.use(projectId?)` | `POST /agent/<id>/use {project_id}` |
| a machine of its own | `project.deploy({mainAgentId})` | `POST /project/<id>/deploy {provider, main_agent_id}` |
| your own machine | `project.deploy({nodeId, mainAgentId, identity})` | `POST /project/<id>/deploy {node_id, main_agent_id, identity}` |
| drop it from that machine | — | `POST /deployment/<id>/unadopt` (the hub calls it) |
| stop the machine | `deployment.pause()` | `POST /deployment/<id>/pause` |

`examples/deployed-agent-chat/index.html` is the whole TS surface in one page —
`Agent.getById` → `agent.use()` → `AgenticProcess.getById` → `prompt` /
`observeTurn` / `loadHistory`. Pinned by `tests/unit/test_deployed_agent_chat_demo.py`.
