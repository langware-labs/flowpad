---
id: 27a144cb-ba9d-4ea8-bb66-b19430de319f
---
# Agent help desk

Give an Agent a hub help desk to answer. A desk is a hub project with
`helpdesk.enabled`; tickets are the conversations guests open against it. The
Agent owns the desk as a message source and answers every ticket — a help desk
exists for people nobody listed, so an empty allowlist is open, not closed.

```python
import flow_sdk
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.data_driver import DataDriver

await flow_sdk.auth.login()

support = Agent(
    name="support",
    model="sm",
    system_prompt="You are first-line support. Answer in two sentences, then ask one question.",
)
await support.save()

# The desk is on the hub, and this login is a member of it. The source is born
# owned by the Agent, so its replies are attributed to the Agent and the desk
# appears on the Agent's stream inbox line, not yours. Saving it again adopts it.
helpdesk = await DataDriver.get("helpdesk")
desk = helpdesk.create_source(
    helpdesk.create_config(desk_project_id=DESK_PROJECT_ID),
    name="Support desk",
    owner=support,
)
await desk.save()
assert desk.provider == "helpdesk" and desk.config["desk_project_id"] == DESK_PROJECT_ID
```

Pinned by `tests/unit/test_agent_helpdesk_snippet.py` (hub legs stubbed) and
live by `tests/hub_tests/test_helpdesk_source_roundtrip.py`.

From here the built-in stream inbox runtime does the rest while Flowpad's server runs:
each poll lists the desk's pool, ingests a ticket's messages onto the hub's own
ids, projects them into the Agent's stream inbox, and runs the Agent on every inbound
message it did not write itself. The driver picks the ticket up and answers the
requester, masked to the desk's brand. Whether a turn's closing text is sent at all is
the Agent's `reply_mode` (`never | auto | always`; a help desk declares `auto`). While the ticket's
assistant is disabled the Agent runs no turn there, whatever its mode: a pickup disables it, a return
enables it, and staff switch it on the ticket (`conversation/<id>/assistant {enabled}`). Enabled again, it
answers from the next message on. A help desk also answers once (`answers_once`): only the ticket's first turn has its text sent
(the thank-you); later turns relay to the team, and the agent writes to the customer only by sending explicitly
(an agent whose `reply_mode` is `always` carries the conversation on instead).

A desk can have two agents with a hard boundary between them. The **support agent** is
the one above: it talks to the customer, and it is untrusted, so it writes to the team
side only as *guest messages* (`flow conversation guest <ticket id> "<text>"`) that the hub screens
before anyone there can read them; it cannot read the team's conversation. The **internal agent**
owns a `flow_conversation` source over the desk's team conversations: it runs the RCA, works
with the team and never talks to the customer. It is called by a guest message that passed
screening, or by a person tagging it; it reaches the support agent only with a *steer*, which
answers a status and never the support agent's words. The desk's page sets both up from its
Support agent / Team agent rows and tells the hub which is which (`project/<desk>/helpdesk_agents`).

Both agents run on the owner's computer when the desk's page sets them up (the support agent may instead be placed in
the cloud, `SUPPORT_AGENT_PROVIDER` in `flow_sdk/builtin/desk_agents.py`: the page saves its source, then deploys its
project the way `flow agent deploy` does, and the machine signs in as the agent's own hub Identity). **The support
agent speaks to the hub under its own Identity wherever it runs.** On a computer signed in as a person, its source
(`speaks_as_agent`) and the `flow` commands its process runs name the agent on each request
(`Flowpad-Acting-Agent`); the hub allows that to a person who administers the agent and treats the request as the
agent's. So it alone posts guest messages, and its pickup is no person attending. A steer is never pushed to a
machine: the hub holds it (`agent/<id>/steers`) and the agent's loop pulls it, runs it and reports the status. When
a person handles the ticket, the turn's reply is not sent to the customer: it reaches the team as a draft guest
message (`draft`) with a copy button, and the steer reports `held`. The
support agent is held to an allow list (`permission_mode` `dontAsk`): `flow conversation guest|close|solved` on the
ticket it works, and reading that ticket's files.

Each agent's last setup step also picks its email channel (`HelpdeskAgent.email`, told to the hub's
`project/<desk>/helpdesk_email`). On the support agent it gives the agent its own address: an email to it from
someone who added the desk opens a ticket in their name, a reply in the same thread joins it, and what the desk
writes there goes back by email; mail from anyone else is dropped. On the team agent it emails what the agent
writes on a ticket's team side to the person given (`team_email`): the account email of someone on the desk's
team, as mail they can mute; any other address is refused. The hub reads and sends this mail itself
(`helpdesk_mail`), so it works the same wherever the agent runs.

Naming the agent is **not a boundary against that computer**: the agent's process runs there with the person's login
and files within reach. The deployment that answers the desk is the one place answering it (`answer_place`).

A ticket ends with a verdict from the desk's staff, its support agent included:
`flow conversation close <ticket id>` closes it now (the customer confirmed it is solved), and
`flow conversation solved <ticket id>` says the desk believes it is — the hub then closes it by itself
after the desk's auto-close days (`helpdesk.auto_close_days`, default 7, 0 = never; set on the desk's
page) unless somebody writes in it first. They call the hub's own `conversation/<id>/close` and
`conversation/<id>/mark_solved`; the hub decides who may, and its answer updates the ticket kept here.

`create_source(..., allowed_senders=[...])` restricts the desk to those hub user
ids; leaving it empty keeps the desk open. Pausing the source (the switch on the
stream inbox line, or `status="disabled"`) stops both polling and answering.
