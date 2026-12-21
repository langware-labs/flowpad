---
id: 2b3bba84-d3fd-45f7-a4c9-086f151a5c60
title: Threaded invite accept target resolution
tags:
- breadcrumb.test.threaded_invite_accept.rules
description: handle_invitation_accept resolves membership targets from LocalInvitation,
  FlowMessage.invite, or the hub accept response so hub-threaded project shares materialize
  and clone
---
# Threaded invite accept target resolution

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.threaded_invite_accept.rules
sites:
  - rel_path: "tests/unit/test_invitation_accept_302.py"
    line: 302
    note: "FAILING? read this tag's rules before editing handle_invitation_accept"
```

## Expected behavior

When a desktop user accepts a shared-entity invitation (project, task, team, organization, compute node, etc.) from an `InviteCard` in a hub-threaded 1:1 conversation (`POST /api/v1/graph/invitation-accept`), `handle_invitation_accept` must materialize the target entity locally and, for a `project` with a `GitOrigin`, run `await ent.setup_from_git_origin()` to clone the repo into the recipient's workspace — even when no local `Invitation` row exists.

## Internals

- **Hub share delivery (`b5658b756`)**: `Project.share` (`flow_sdk/builtin/project.py`) posts one membership grant to hub `POST /api/v1/graph/project/<id>/members`. The hub threads a `FlowMessage(kind="invitation", invite=MessageInvite(...))` into the 1:1 `Conversation(carries_invite=True)` between sharer and recipient and pushes that `FlowMessage` over WS (`HubWsBridge`). No local `Invitation` row is required for the recipient to see `InviteCard` (`ui/src/components/conversation/InviteCard.tsx`) and click Accept.
- **Hub accept response**: `GET /api/v1/graph/members/accept?invitation-id=<id>` grants the role, updates `FlowMessage.invite.state = "accepted"`, and responds with `302 Found` and `Location: <hub>/<entity_type>/<entity_id>` (e.g. `/project/<uuid>`) for non-conversation targets, `200` JSON `{"data": "<type>-<id>"}`, or `409` if already accepted.
- **Desktop target resolution (`flow_sdk/app/actions/flow_message_action.py`, `handle_invitation_accept`)**: resolves `(target_type, target_id, target_name)` in order:
  1. Local `Invitation.get_one({"id": inv_id})` (also runs `accept_mark_preview_read` when present).
  2. Local `FlowMessage` with `kind == FlowMessageKind.INVITATION.value` whose `invite.invitation_id == inv_id`.
  3. Non-conversation/non-flow-message entity `(type, id)` parsed from the hub accept response (`200` `data` or `302` `Location` path segments) when `SchemaRegistry.get_entity_cls(type)` recognizes it and `is_valid_uuid(id)` holds.
- **Post-accept project setup**: once `(target_type, target_id)` resolves to `"project"`, `handle_invitation_accept` fetches `GET /api/v1/graph/project/<id>` from the hub, materializes the remote mirror via `materialize_remote_membership_entity`, and calls `await ent.setup_from_git_origin()`.

## Invariants

- Never assume a local `Invitation` row exists when `handle_invitation_accept` runs for a hub-threaded share.
- `302` redirects to `/login` remain authentication failures and must never trigger local cleanup or target materialization.
- `conversation` and `flow_message` targets continue to use the conversation join/sync path (`linked_conv_id` / `linked_fm_id`), never the membership-target branch.

## Failure modes

- Resolving `membership_target` solely from `LocalInvitation.get_one({"id": inv_id})` leaves `membership_target = None` for hub-threaded `FlowMessage.invite` shares. `handle_invitation_accept` logs `accept redirected to a non-conversation entity landing (asset target)` and returns `200 OK` without fetching the project or running `setup_from_git_origin()`, leaving the recipient with no local project row and empty `fs_storage_mount_path`.
