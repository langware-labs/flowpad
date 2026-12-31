# Project stakeholders — a room and a trusted person, attached from a conversation

precondition: an isolated instance (`scripts/instance_ctl.sh launch <name>`) with at least one project.
`project_stakeholders.md.ts` spawns the channel doubles for Slack itself
(`tests/e2e/channel_doubles.py --channels slack`) and removes what it made.

What is being proved: a message in a room lands in a conversation that knows its room; the room, and a
person once trusted, attach to the conversation's project; the project's People tab (in the URL) lists
them, detaches one and takes it back with Undo. Stakeholders stay on this computer.

Setup, once: `[api]` the local user and a project (`GET /graph/project`); a Slack source on the double
whose channel is `{id, name: "#room-<nonce>"}`, verified; the doubles' `POST /deliver`, then
`POST /graph/data_source/<id>/sync`; the source's conversation (`GET /graph/conversation`), once its
room has its name, is filed in the project (`PATCH project_id`).

test 1 — the room, in the stream inbox and on the conversation:
- [browser] `/dock/stream_inbox`: the row carrying the nonce wears a source chip with
  `data-room="#room-<nonce>"`, and is the source's conversation
- [browser] the conversation: `room-chip` reads the room's name; its menu's
  `room-attach-<project id>` attaches it, and a `stakeholder-project-chip` appears beside the room

test 2 — a person: trust first:
- [api] the room is attached (`POST /graph/project/<id>/stakeholders-attach`; no change after test 1)
- [browser] the participant's name opens its menu: `participant-attach-<project id>` is disabled
  ("trust first"); `participant-trust`, then the same item attaches — a second project chip and a
  `trusted-check`
- [api] `GET /graph/project/<id>/stakeholders` holds the room and the person

test 3 — the People tab:
- [browser] the project's home → `project-home-tab-people`: the URL ends in `/project-people`, and
  `people-stakeholder` lists two rows
- [browser] `people-detach` on the room: one row, "#room-<nonce> detached"; `people-undo`: two rows
- [browser] a fresh load of that URL shows the same two rows
