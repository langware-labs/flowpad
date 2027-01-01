---
id: a92e3231-5645-518c-b65b-a2ae5ba6ff65
---

# Conversation Model

The `Conversation` entity (`flow_sdk/builtin/conversation.py:96`) is the durable
spine of the collaboration subsystem: a thread of `FlowMessage`s that can be
shared to the hub, fanned out to other machines, and re-projected on receipt.
This document covers the entity's field *semantics*, the projection invariant
that protects message state, the deterministic project-resolution algorithm, and
the ownership model — and the WHY behind each.

It does **not** cover the roster/invite mechanics (see
[`./invites-members-identity.md`](./invites-members-identity.md)), the message
record itself (see [`./messages-and-attachments.md`](./messages-and-attachments.md)),
or the hub-side fan-out and receive loader (see
[`./hub-fanout-and-loader.md`](./hub-fanout-and-loader.md)). For the underlying
record/index machinery see [`../data-management/record-model.md`](../data-management/record-model.md);
for `TypeId` grammar see [`../typeid.md`](../typeid.md).

## Position in the stack

```
conversation.jsonl  ──projection──►  Conversation (DB row)  ──render──►  UI
  (source of truth)                    message_ids / message_count
  one pointer per FlowMessage          + title/kind/participants/…
```

The on-disk `conversation.jsonl` pointer index is the source of truth for
*which* messages belong to a conversation and in what order. The DB `Conversation`
row is a rebuildable index over it. Message *content* never lives on the
conversation; each pointer resolves to an independent `FlowMessage` record fetched
by id.

## Entity schema & field semantics

Defined at `flow_sdk/builtin/conversation.py:109-153`. The interesting fields are
the ones whose meaning is not obvious from the type:

### `title` (`:110`)
Optional human label. Nullable; the UI falls back to `(untitled)`.

### `kind` / `ConversationKind` (`:14`, `:116`)
`DIRECT` (default) is an ordinary 1:1 or group thread. `COMMUNITY` marks a
support-center "ticket": a guest opens it against the canonical community project
and staff replies are displayed under the project's single
`community.display_name` identity rather than the individual responder. The field
is **hub-authoritative** — stamped by `Project.start_guest_conversation` on the
hub and **never** honored from a client-supplied payload (anti-spoof). Treat any
`kind` arriving in a client write as untrusted.

#### A help-desk ticket (`HELPDESK`) reads the same for everyone
- **The ticket is the requester's view, and every participant sees exactly that.** No staff name appears in it,
  neither as a sender nor in a line's text: every sender but the requester shows as the desk
  (`helpdesk.display_name`), and a line that names its staff sender names the desk (the hub masks the copy it relays).
- **Staff names live only on the ticket page's team side**, read from typed fields (the message's real
  `sender_id`, `ticket_event`, the session row), never from text.
- **Every act on a ticket is a `ticket_event` message the hub writes** in the call that does it: `picked_up`
  (pickup, join, or the reply that seats a staffer), `returned`, `closed`, `reopened`, `solved` —
  `metadata.ticket_event = {event, by}`, kept as `FlowMessage.ticket_event`. Its text is for the requester,
  under the desk's name. (`viewed` is the exception: it is said only in the team conversation, and it is never
  unread and never a notification.) State fields (`picked_up_by`, `status`) say what is true now; the messages are the history.
- **A ticket is one thread.** Its messages are never folded into threads of their own, and a reply quoting a
  ticket message never roots a thread.

### `initiated_by`
The hub-side owner, copied as is from the hub's `Conversation.initiated_by` (a
plain `HUB_READ` field, same name on both sides). Owner checks read it: the
delete kind (`handle_conversation_delete_archived`: own-delete vs leave vs
decline, and delete-for-everyone), the message-delete gate, ConversationView's
`isConversationOwner`, and StreamInboxView's `deleteKindOf(conv, cloudUserId)`.
**It MAY be null:** the hub only stamps `initiated_by` for project-created
conversations, so share- and diagnostics-created conversations carry no owner,
and a conversation that never left this machine has none (its owner is the
local user; `remote` is false). Every receive path keeps a null as null and
never stamps the *local* user, so every `initiated_by ==` comparison is written
null-safe.

`created_by` is only the local row's attribution, not the owner.

### `remote_project_id` / `remote_project_name` (`:127-128`)
The *sender's* project identity, carried across the machine boundary. A project id
is local to one machine, so these preserve "which project this came from over
there" for display and for the receiver's own project mapping. They are descriptive
metadata, never used as a local foreign key.

### `members`
The roster, shape `[{user_id, email, name, role}]`. This is the authoritative
membership + role list and the basis for ownership/authz decisions. Roles
(`owner`, `member`, …) are detailed in
[`./invites-members-identity.md`](./invites-members-identity.md).

### `message_count` / `message_ids` (`:129-130`)
**Projections** of `conversation.jsonl`, never authored directly — see
[The projection guard](#the-projection-guard). `message_ids` is a JSON-encoded
list of typed pointers `[{"typeid": "flow_message-<id>", "ts": "<ISO>"}, …]`
ordered oldest-first by jsonl append order; `message_count` is its length.

A hub row keeps no pointer log. It carries `message_count` and its newest message as
`latest_message_id` / `latest_message_at` instead, read-only and recomputed from the real child
messages on every add/remove. The TS SDK reads a row's newest message through
`Conversation.latestMessagePointer` — the log's latest pointer, or the hub's named message when there
is no log — so the stream inbox batches every row's preview into one `$IN` read on both backends.
`conversationMessageIds` stays the log only: a hub row has none.

### Message-status sharing
Receipt sharing is not Conversation state. Each FlowPad installation controls
whether it emits `delivered` and `received` acknowledgements through
`preferences.notifications.share_message_status`. Existing receipt data remains
visible, and the preference does not affect acknowledgements shared by peers.

### `dismissed_at` (`:139`) vs `archived_at` (`:145`)
Two independent suppression clocks with the same **auto-revive** semantics:
hidden *until* a `FlowMessage` newer than the timestamp lands, at which point new
activity revives the row.

```
dismissed_at  → hides from the Recent Conversations STRIP only; Stream Inbox ignores it.
archived_at   → hides from BOTH the Stream Inbox and the Recent strip.
```

Per-message `FlowMessage.is_read` is orthogonal and unaffected by either.

### `remote`
Inherited from `Entity`; the comment at `:146-149` flags that it is meaningful for
conversations specifically: `True` once `share()` has created the hub-side mirror
(same id), after which replies route through the bridge. `task_id` is **not** a
field — it now lives in `shared_context_entities` (see [Ownership](#ownership-semantics)).

## The projection guard

The single most important invariant: `message_ids` and `message_count` are
**derived state**, writable only by the projection writer. This is enforced
structurally, not by convention.

`_PROJECTED_FIELDS = {"message_ids", "message_count"}` and a module-level
`_PROJECTION_SENTINEL` object are declared at `conversation.py:36-38`. The entity
overrides `__setattr__` (`:565-574`):

```
__setattr__(key, value):
    if key in _PROJECTED_FIELDS and not self._allow_projection_write:
        raise AttributeError("…write via the projection writer, not directly")
    super().__setattr__(key, value)
```

The only sanctioned writer is `_set_projection(key, value, sentinel)`
(`:590-598`): it checks `sentinel is _PROJECTION_SENTINEL` (else `PermissionError`),
flips the `_allow_projection_write` latch via `object.__setattr__`, performs the
write, and clears the latch in a `finally`. Application code cannot reach the
sentinel, so it physically cannot author these fields.

The sole legitimate caller is `project_pointers_to_entity(rec, notify)` in
`flow_sdk/fs_store/operations/conversation.py:150` (it calls `_set_projection` at
`:205-206`). It reads the jsonl pointer index, recomputes `message_ids`/`count`,
sets recency from `max(FlowMessage.updated_date)`, and saves — guarded by a
change check so an unchanged projection is a no-op. This is the function the
hub fan-out and receive paths invoke as bundles are unpacked
(`flow_message_action.py`, `materialize_flow_message.py`); see
[`./hub-fanout-and-loader.md`](./hub-fanout-and-loader.md).

> NOTE: the entity docstring and some call sites refer to this writer as
> `ConversationRecord.sync_to_db`. There is no `ConversationRecord` class in the
> tree today; the live writer is `project_pointers_to_entity`. Same contract,
> renamed.

One leak to plug: generic graph CRUD round-trips the whole entity dump on every
save, which includes the projection fields. `apply_field_updates` (`:576-588`)
silently strips `_PROJECTED_FIELDS` from inbound PUT/PATCH bodies so a normal save
doesn't trip the guard — keeping CRUD working without making the guard leaky.

## The project-resolution algorithm

A conversation's owning `project_id` is computed **once, deterministically, at
every init point** (local create, share, hub receive) via the single classmethod
`resolve_project_id` (`conversation.py:299-353`). The rule: the project follows
the *shared/target entity*, never the client's ambient "active project".

```
@classmethod
async resolve_project_id(cls, shared_context_entities=None, *, fallback=None) -> str | None:
    for ref in shared_context_entities or []:
        tid = _coerce_context_typeid(ref)          # :120
        if tid is None or not tid.id:
            continue
        model = SchemaRegistry.get_entity_cls(tid.type)
        if model is None:
            continue
        target = await model.get_one({"id": tid.id})          # DB row only
        proj = await target.effective_project_id() if target is not None else None
        if proj:
            return proj                            # first non-null wins
    return fallback                                # explicit scope, else None
```

`_coerce_context_typeid` (`:120-134`) normalizes the heterogeneous wire shapes a
context ref can take — a `TypeId`, a `"<type>-<id>"` string, or a
`{"type","id"}` dict — into a `TypeId`, returning `None` for anything
unparseable. The resolver deliberately reads DB rows only (`get_one` +
`effective_project_id`), NOT `Entity.project_id_of` (`entity_model.py:3204`):
that primitive's `get_by_id` lets a type recover itself from disk, and binding a
conversation to a project is durable install consent, so it must never be
decided from a filesystem scan. An unresolvable entity leaves the conversation
unbound and the receiver chooses.

Resolution order and the deliberate `None` tail:

```
1. first shared-context entity that resolves to a project   → that project
2. else the explicit `fallback` (a request/scope project_id) → fallback
3. else None  ── a pure entity-less cross-user chat is left  → None
                 project-less BY DESIGN; the receiver maps a
                 project for that one case, separately.
```

The `None` case is intentional, not a bug: an entity-less direct chat between two
users has no shared entity to anchor a project, and forcing one would mis-file it.
The receiver side handles project mapping only in that scenario.

## Ownership semantics

Ownership resolves from the hub's owner, never from `created_by` (the local
row's attribution, a local user uuid that is no cross-machine owner key):

- `initiated_by` is the hub's owner field, copied as is; the owner checks (delete
  kind, delete-for-everyone, message-delete gate, `isConversationOwner`,
  `deleteKindOf`) compare against it null-safe, since it MAY be null.
- The roster, carried in `members`, holds the same owner as its `owner` role —
  the signal the hub gates on — for display and role decisions.

(Details and the roster's hub/local/UI three-way resolution live in
[`./invites-members-identity.md`](./invites-members-identity.md).)

### `task_id` lives in shared context

There is no `task_id` field. The conversation's parent task is one of its
`shared_context_entities`, read back via:

```
conv.first_context_of_type('task', bucket='shared')   # entity_model.py:3413
```

This unifies "the task this conversation is about" with every other shared anchor
(markdown, skill, agent), so the project resolver above treats the task like any
other context entity — no special-casing.

## Control / data flow summary

```
create / share / receive
        │
        ├─ resolve_project_id(shared_context_entities, fallback)   ── once, here
        │
        ├─ share():  super().share() → hub mirror (same id, remote=True)
        │            link docs as children, push skill/agent nodes,
        │            invite recipients (MembershipRequest per email)
        │
        ▼
conversation.jsonl  ◄── append FlowMessage pointer (source of truth)
        │
        ▼
project_pointers_to_entity(rec)   ── ONLY writer of message_ids/count
        │   (via _set_projection + sentinel)
        ▼
Conversation row  ── updated_date = max(message.updated_date) ── stream inbox order
        │
        ▼
UI (Stream Inbox / Recent strip)   ── dismissed_at / archived_at gate visibility
```

Every arrow that mutates message state passes through the jsonl index and the
projection writer; nothing writes `message_ids`/`message_count` directly. Every
arrow that decides "which project / who owns this" reads the shared entity or the
roster, never ambient client state. Those two disciplines — projection as the only
message-state writer, derived-not-ambient ownership/project — are the load-bearing
invariants of the conversation model.
