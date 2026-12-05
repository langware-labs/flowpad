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
    issues:
      - ui/src/components/conversation/ConversationMembersLine.tsx shows a Flowpad conversation's members as name and email, while ui/src/components/conversation/ChannelParticipants.tsx shows a channel conversation as a channel chip and its raw addresses.
    about:
      - ui/src/components/conversation/ConversationMembersLine.tsx
      - ui/src/components/conversation/ChannelParticipants.tsx
  - text: A message channel conversation supports participants on every channel, when relevant.
    basis: stated
    issues:
      - flow_sdk/builtin/conversation.py:219 keeps a channel conversation's people as `address`, a list of plain strings with no name.
    about:
      - flow_sdk/builtin/conversation.py:219
  - text: A participant is a profile of a user, like the hub profile; it is stored locally and potentially synced with the cloud.
    basis: stated
    issues:
      - flow_sdk/builtin/flow_message.py:761 keeps a channel message's sender and recipients as values on the message; no stored profile is linked to a channel participant.
    about:
      - flow_sdk/builtin/flow_message.py:761
      - flow_sdk/sources/values/items.py:139
requirements:
  - text: One participants component draws every conversation's participants, replacing ConversationMembersLine and ChannelParticipants in ui/src/components/conversation.
  - text: A conversation keeps its participants as entries that can each name a stored profile, and `Conversation.address` is read from them (flow_sdk/builtin/conversation.py).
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
      - flow_sdk/builtin/user.py:376 `upsert_contact` saves nobody who has neither an email nor a hub id, so a profile known only by a channel id cannot be saved.
      - flow_sdk/sources/values/items.py:139 `UserProfile` is a value carried on a message; no local row holds a profile on a provider.
      - No code in flow_sdk, ts_sdk/src or ui/src reads the hub's `profiles` action, so the user's own linked cloud profiles are not saved locally.
    about:
      - flow_sdk/builtin/user.py:354
      - flow_sdk/sources/values/items.py:139
  - text: 'A profile has local fields that let the user manage contacts, for example trusted: bool. The user may allow automations to run only for approved users, to avoid prompt injection from outsiders.'
    basis: stated
    issues:
      - flow_sdk/builtin/user.py:128 `User` has no `trusted` field and no other field for managing a contact.
      - The only sender approval is `allowed_senders`, a list of addresses on one data source read by an agent's serve loop (flow_sdk/builtin/agent_serve.py:702); it is not a field of a profile.
      - flow_sdk/stream_inbox/message_tags.py:167 `scoped_rules` chooses the automations of a message by tag, target and scope only, with no condition on who sent it.
    about:
      - flow_sdk/builtin/user.py:128
      - flow_sdk/builtin/agent_serve.py:702
      - flow_sdk/stream_inbox/message_tags.py:167
  - text: We never download the profiles of a channel and connect them locally. Profiles are added explicitly by the user, and marked trusted by the user.
    basis: stated
    issues:
      - flow_sdk/app/actions/flow_message_action.py:137 `_learn_address_book` saves every member of a conversation roster as a contact when a conversation is created, received, shared or accepted, without the user adding them.
      - flow_sdk/app/actions/address_book_action.py:50 `scan_address_book` saves the people of every known roster in one pass.
    about:
      - flow_sdk/app/actions/flow_message_action.py:137
      - flow_sdk/app/actions/address_book_action.py:50
requirements:
  - text: A profile is a stored local row keyed by its provider and the provider's id, so a person with no email and no hub id can be saved (flow_sdk/builtin/user.py).
  - text: The user's own linked cloud profiles are read from the hub and saved locally.
  - text: The local profile gets user-managed fields, starting with `trusted`, that never leave the machine.
  - text: An automation can be limited to messages from approved profiles (flow_sdk/stream_inbox/message_tags.py `scoped_rules`).
  - text: '`_learn_address_book` and `scan_address_book` stop saving people on their own: a person becomes a profile only by the user''s action (flow_sdk/app/actions/flow_message_action.py, flow_sdk/app/actions/address_book_action.py).'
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
      - flow_sdk/stream_inbox/message_tags.py `enroll` queues classification for every incoming message that is not from the user or their own agent, whoever sent it.
      - flow_sdk/schema/data_spec/message_processing_spec.py `classification_runs` defaults to true, so a classification on arrival starts the automations of the tags it adds, with no check of the sender.
      - flow_sdk/schema/data_spec/message_sender_spec.py `MessageSender` carries a kind, an id, a channel and an address, and nothing that says whether the sender is trusted, so the message channel API cannot refuse an untrusted sender.
    about:
      - flow_sdk/stream_inbox/message_tags.py
      - flow_sdk/schema/data_spec/message_processing_spec.py
      - flow_sdk/schema/data_spec/message_sender_spec.py
  - text: There is no exception for untrusted messages.
    basis: stated
requirements:
  - text: The message channel API (flow_sdk/sources and the stream inbox projection) carries one trust verdict with every inbound message, read from the sender's local profile, and every consumer reads that one field.
  - text: '`enroll` leaves a message from an untrusted profile unprocessed, with no classification and no automation, and enrolls it when the user approves the profile (flow_sdk/stream_inbox/message_tags.py).'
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
