---
id: a5adb3f2-11b4-486d-b64c-63f54fca6f49
title: Profiles
tags:
- profiles
- profiles.participants
- profiles.cloud
- profiles.local
- profiles.groups
- profiles.untrusted_messages
- profiles.scope
- profiles.team_trust
description: Who the user knows — profiles, connections, groups and trust — on this
  machine and in the cloud, and what an untrusted sender's message may start.
---
# Profiles

> Statements by the owner. Do not edit without the owner's approval.

```statements
tag: profiles.participants
statements:
  - text: Participants of a conversation are shown in the same format in every conversation.
    basis: stated
    about:
      - ui/src/components/conversation/ParticipantsLine.tsx
      - ui/src/hooks/use-participants.ts
  - text: A message channel conversation supports participants on every channel, when relevant.
    basis: stated
    about:
      - flow_sdk/builtin/conversation.py
      - flow_sdk/stream_inbox/projection.py
  - text: A participant is a profile of a user, like the hub profile; it is stored locally and potentially synced with the cloud.
    basis: stated
    issues:
      - flow_sdk/builtin/conversation.py keeps `participants` as channel, address and name values; a participant is matched to a stored contact by a lookup on its profile (`User.find_by_profile`), and a participant the user never added has no stored profile.
    about:
      - flow_sdk/builtin/conversation.py
      - flow_sdk/schema/data_spec/contact_profile_spec.py
      - flow_sdk/builtin/user.py
requirements:
  - text: Decide whether a participant the user never added gets a stored profile row, given that profiles are added only by the user (profiles.local).
```

```statements
tag: profiles.cloud
statements:
  - text: Only the user may upload their own profile to the cloud, with their consent.
    basis: stated
    issues:
      - In the hub repository, flowpad/hub/app/actions/membership/services.py:268 creates a User row with status `invited` for an email another user invited, before that person signed in.
  - text: 'Only the user may upload a connection to their cloud. A connection is untrusted: the user may declare whatever they want.'
    basis: stated
    issues:
      - 'The hub repository has no entity that holds a user''s declared connections, and this project has no action that uploads one: a contact is saved as a local row only (flow_sdk/app/actions/flow_message_action.py:161).'
    about:
      - flow_sdk/app/actions/flow_message_action.py:137
  - text: If a user declares a profile the cloud is not aware of, the cloud ignores it, because only a user may create their own verified profile in the cloud.
    basis: stated
    issues:
      - In the hub repository, flowpad/hub/app/actions/membership/services.py:268 creates a User for an invited email the cloud did not know, where the statement says it is ignored.
requirements:
  - text: In the hub repository, an invitation to an email the cloud does not know is kept as a pending invitation and creates no User row until that person signs in (flowpad/hub/app/actions/membership/services.py).
  - text: The hub gets an owner-only entity for a user's declared connections, stored as untrusted, and the desktop gets an explicit upload action for it.
  - text: When an uploaded connection names a profile the hub does not hold, the hub drops that profile and creates nothing for it.
```

```statements
tag: profiles.local
statements:
  - text: All of the user's profiles are saved locally.
    basis: stated
    issues:
      - No code in flow_sdk, ts_sdk/src or ui/src reads the hub's `profiles` action, so the user's own linked cloud profiles are not saved locally.
    about:
      - flow_sdk/builtin/user.py
      - flow_sdk/schema/data_spec/contact_profile_spec.py
  - text: 'A profile has local fields that let the user manage contacts, for example trusted: bool. The user may allow automations to run only for approved users, to avoid prompt injection from outsiders.'
    basis: stated
    about:
      - flow_sdk/builtin/user.py
      - flow_sdk/stream_inbox/trust.py
  - text: We never download the profiles of a channel and connect them locally. Profiles are added explicitly by the user, and marked trusted by the user.
    basis: stated
    issues:
      - flow_sdk/app/actions/flow_message_action.py `_learn_address_book` still saves every member of a Flowpad conversation roster as a contact (untrusted, with no profile) when a conversation is created, received, shared or accepted, without the user adding them.
      - flow_sdk/app/actions/address_book_action.py `scan_address_book` still saves the people of known rosters when a contact's conversations are listed; the user-facing scan action and its Refresh button are gone.
    about:
      - flow_sdk/app/actions/flow_message_action.py
      - flow_sdk/app/actions/address_book_action.py
requirements:
  - text: The user's own linked cloud profiles are read from the hub and saved locally.
  - text: '`_learn_address_book` and `scan_address_book` stop saving people on their own; the roster names a conversation needs are read from the roster, not from contact rows (flow_sdk/builtin/conversation.py reads contacts as an identity cache today).'
```

```statements
tag: profiles.groups
depends_on:
  - profiles.local
statements:
  - text: The user may store a channel with several participants as a group. This is optional, never mandatory. Groups are local to the user, for their own management.
    basis: stated
    issues:
      - ui/src/components/contact-picker/CreateContactsGroupDialog.tsx is opened only from ContactsDialog and builds a group from picked contacts; no action stores a channel conversation as a group.
      - flow_sdk/builtin/contacts_group.py:25 a group member is `{user_id, email, name}`, so a participant known by a phone number or a channel id cannot be a member.
    about:
      - flow_sdk/builtin/contacts_group.py:22
      - ui/src/components/contact-picker/CreateContactsGroupDialog.tsx
requirements:
  - text: A channel conversation offers "Save as group", which stores its participants as a local ContactsGroup.
  - text: A ContactsGroup member names a profile, on any provider, in place of a copied `{user_id, email, name}` entry (flow_sdk/builtin/contacts_group.py).
```

```statements
tag: profiles.untrusted_messages
depends_on:
  - profiles.local
  - profiles.scope
  - profiles.team_trust
statements:
  - text: A message received from an untrusted profile never goes through automation or processing; the user has to approve the profile first. This includes the classification of messages. This is supported at the message channel API level.
    basis: stated
    issues:
      - The verdict is stored on the message as `message_processing.classification = blocked` (flow_sdk/stream_inbox/message_tags.py `enroll`), not carried by `MessageSender`; a consumer that reads a message without its processing state does not see it.
    about:
      - flow_sdk/stream_inbox/message_tags.py
      - flow_sdk/stream_inbox/trust.py
      - flow_sdk/schema/data_spec/message_processing_spec.py
      - flow_sdk/builtin/user.py
  - text: There is no exception for untrusted messages.
    basis: stated
    issues:
      - flow_sdk/stream_inbox/message_tags.py `enroll` does not hold a message on a channel an agent answers (`trust.answered_by_agent`), following profiles.scope; the user can also release one held message with Run once (`trust.release`) without trusting its sender.
    about:
      - flow_sdk/stream_inbox/trust.py
requirements:
  - text: Decide whether Run once, and the channels an agent answers, are allowed by "no exception", or must go.
```

```statements
tag: profiles.scope
statements:
  - text: 'These rules are for desktop mode only: they are given to the user, not to an agent. For now an agent does not update profiles at all.'
    basis: stated
    about:
      - flow_sdk/cli/commands/contacts_cmd.py
```

```statements
tag: profiles.team_trust
depends_on:
  - profiles.local
statements:
  - text: The user may trust a hub team; its members are then trusted automatically.
    basis: stated
    issues:
      - flow_sdk/builtin/team.py:11 `Team` holds a name only; nothing marks a team as trusted, and no trust is read from team membership.
    about:
      - flow_sdk/builtin/team.py:11
requirements:
  - text: A team gets a local `trusted` mark set by the user, and a sender who is a member of a trusted team, by the hub's roster, counts as trusted.
```

## Rooms and project stakeholders

A **room** is a place on a channel that several people write in — a Slack channel, a WhatsApp group. It is a
`ChatRoom` value (`contacts.room`: `channel`, `address`, `name`; `flow_sdk/schema/data_spec/chat_room_spec.py`),
like a `ContactProfile` is for a person. A conversation held in a room carries it as `Conversation.room`; its
`participants` are the people who wrote there, never the room. A driver lists its rooms with `rooms()`
(`flow_sdk/sources/families.py`, default none).

A project has **members** (the hub's roster: who has access) and **stakeholders** (who it is about): rooms and
contact profiles attached to it, `Project.stakeholders`. Stakeholders are kept on this computer only — never in
git, never on the hub (`tests/fixtures/cloud_share_contract.json`). The rules:

- A room attaches freely; attaching it does not attach the people in it.
- A person attaches only once trusted (`UNTRUSTED` otherwise).
- One room or profile can be attached to several projects. Attach and detach are idempotent
  (`Project.set_stakeholder`).

The address book is one list of people and rooms (`GET graph/contacts?project=&text=&discover=&kind=room`), the
project's members and stakeholders first. Each line is an `AddressBookPerson` or an `AddressBookRoom`
(`flow_sdk/schema/data_spec/address_book_spec.py`); a room's `conversation_id` is empty while it has no conversation.
`flow contacts list|find [--project]` reads it; `flow contacts attach|detach <channel> <address> [--room]` changes a
project's stakeholders. `discover`, and a search that finds nothing, ask the channels for their rooms — through the
running sources that can open a room (`DataSource.posting_to_rooms`), the same ones a room's first message goes out by.

In the app: the room is a chip on the Stream Inbox row and on the conversation's participants line (its menu attaches
it to the project); the project's home has a **People** tab (`/dock/project/<id>/project-people`) with members
beside stakeholders; New conversation offers a room that has no conversation yet and opens it with the first
message (`Conversation.start_in_room`). The hub shows none of this.

**New conversation picks the channel first.** The icon beside **To** is what the conversation is held on: Flowpad, or
one of the user's own accounts whose driver can write to somebody first (`DataDriver.starts_with`: `email` for a
mailbox, `address` for a channel that knows people by its own address, empty for one that only answers). To and the
address book then list only the people that channel reaches (`participantsOn`): on Flowpad whoever has an email or a
hub id, on a mailbox whoever has an email, elsewhere whoever has a profile there. It starts with one person and text
only, from the picked account (`Conversation.start_with_person(..., source_id=, subject=)`).
