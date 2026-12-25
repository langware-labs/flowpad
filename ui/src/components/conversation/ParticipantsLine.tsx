import { useState, type ReactNode } from 'react';
import { ChevronDown, X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { accountKey, contactToParticipant, dataContext, foldAddress, type Conversation, type ConversationParticipant, type TypeId } from '@sdk';
import { ContactsGroupDialog } from '@src/components/contact-picker/ContactsGroupDialog';
import { ContactName } from '@src/components/contacts/ContactName';
import { StakeholderChip, StakeholderMenu } from '@src/components/stakeholders/StakeholderMenu';
import { useStakeholderProjects } from '@src/components/stakeholders/use-stakeholders';
import type { PersonRef } from '@src/components/contacts/person';
import { isPerson, readableAddress, useParticipants, useTrust, type Participant } from '@src/hooks/use-participants';
import { useReplyPeople } from '@src/hooks/use-reply-people';
import { errorMessage } from '@src/lib/error-message';
import { AddPeopleButton } from './AddPeopleButton';
import { ContactDialog } from './ContactDialog';
import { SourceChip, useChannelAttribution } from './channel-attribution';
import { TrustChip, TrustedCheck } from './trust-marks';
import { TaskParticipantsLine } from './TaskParticipantsLine';
import { TicketAssistantSwitch } from './TicketAssistantSwitch';

type ParticipantsProps = {
  conversation: Conversation;
  typeId: TypeId | null;
  /** The message the composer answers; null: the newest. On email it decides who the reply goes to. */
  answeringId?: string | null;
  /** What closes the line, whichever of the two draws it. */
  end?: ReactNode;
};

export function ParticipantsLine(props: Omit<ParticipantsProps, 'end'>) {
  const end = <TicketAssistantSwitch conversation={props.conversation} />;
  const fallback = <PeopleLine {...props} end={end} />;
  return props.conversation.isChannel ? (
    <TaskParticipantsLine key={props.conversation.id} conversation={props.conversation} fallback={fallback} end={end} />
  ) : fallback;
}

/**
 * Who a conversation is with, one line, the same on every channel: the room it is held in (logo +
 * room name), then each person's name, address and the user's trust in them — a green check, or
 * "untrusted" with an inline Trust. A room chip and a name on an outside channel open a menu that
 * attaches them to a project. Trust and stakeholders are kept on the person's own machine, so a
 * runtime with no local store or nobody at it (the hub, an agent's box) draws the people without them.
 *
 * Where the people are a message's recipients (email) the line reads as a mail's address line: To, who the
 * next reply goes to, and Cc, who it copies.
 */
function PeopleLine({ conversation, typeId, answeringId, end }: ParticipantsProps) {
  const showTrust = dataContext.caps.localFiles && dataContext.caps.attended;
  const room = conversation.room;
  // A room is drawn as its chip, never as a person (a conversation stamped before rooms listed it as one).
  const roomKey = room && accountKey(room.channel, room.address);
  const participants = useParticipants(conversation, typeId, showTrust).filter((p) => accountKey(p.channel, p.address) !== roomKey);
  const { trust } = useTrust();
  const { attributionForConversation } = useChannelAttribution();
  const { projects } = useStakeholderProjects(showTrust && conversation.isChannel);
  const [contact, setContact] = useState<PersonRef | null>(null);
  const [groupOf, setGroupOf] = useState<ConversationParticipant[] | null>(null);
  const [removing, setRemoving] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const { t } = useLingui();
  const reply = useReplyPeople(conversation, answeringId);
  if (!participants.length && !room) return null;
  // An address the reply goes to that is nobody on the line (a Reply-To of its own) is drawn by its address.
  const personAt = (address: string): Participant =>
    participants.find((p) => foldAddress(p.address) === foldAddress(address)) ?? {
      key: address,
      name: address,
      address,
      channel: conversation.channel ?? '',
      trusted: false,
      isSelf: false,
      contact: { kind: 'person', name: address, channel: conversation.channel ?? '', address },
    };
  const remove = async (address: string) => {
    setRemoving(true);
    setFailure(null);
    try {
      await conversation.changePeople({ remove: [address] });
    } catch (e) {
      setFailure(errorMessage(e, t`Could not remove this person`));
    } finally {
      setRemoving(false);
    }
  };
  // The people of a channel conversation, kept as a group to write to again: offered once there are two.
  const others = showTrust && conversation.isChannel
    ? participants.flatMap((p) => (p.isSelf || !isPerson(p) ? [] : [contactToParticipant(p.contact)].filter((x) => !!x)))
    : [];
  const attribution = conversation.isChannel ? attributionForConversation(conversation) : null;
  const projectId = conversation.project_id ?? null;
  const here = projects.find((p) => p.id === projectId);
  /** One person; `removable`: with the × that stops copying them. */
  const person = (p: Participant, removable = false) => {
    // Somebody on an outside channel can be attached to a project; a Flowpad member is its member.
    const outside = showTrust && conversation.isChannel && !p.isSelf && isPerson(p);
    const name = <span className="truncate font-medium text-foreground">{p.name}</span>;
    return (
      <span key={p.key} className="group/person inline-flex min-w-0 items-center gap-1" data-testid="participant">
        {outside ? (
          <StakeholderMenu
            kind="person"
            projects={projects}
            entry={{ channel: p.channel, address: p.address, name: p.name }}
            projectId={projectId}
            trusted={p.trusted}
            onTrust={() => trust(p)}
            onOpenContact={() => p.contact.kind === 'person' && setContact(p.contact)}
            testId="participant"
            heading={
              <>
                <SourceChip attribution={attribution} iconOnly />
                <span className="font-medium text-foreground">{p.name}</span>
                <span className="truncate">{p.address}</span>
              </>
            }
          >
            <button type="button" className="min-w-0 truncate hover:underline" data-testid="participant-name">
              {name}
            </button>
          </StakeholderMenu>
        ) : (
          // A Flowpad member: the name opens what they are (a person's card, the agent, the team).
          <ContactName
            contact={p.contact}
            className="truncate font-medium text-foreground"
            testId="participant-name"
          >
            {p.name}
          </ContactName>
        )}
        {readableAddress(p) && (
          <span className="truncate text-muted-foreground">&lt;{p.address}&gt;</span>
        )}
        {outside && here?.holdsStakeholder('person', p.channel, p.address) && (
          <StakeholderChip name={here.displayName} />
        )}
        {p.isSelf ? (
          <span className="text-[10px] text-muted-foreground">
            <Trans>you</Trans>
          </span>
        ) : !showTrust || !isPerson(p) ? null : p.trusted ? (
          <TrustedCheck />
        ) : (
          <TrustChip onTrust={() => trust(p)} />
        )}
        {removable && (
          <button
            type="button"
            className="rounded text-muted-foreground opacity-0 hover:text-foreground focus-visible:opacity-100 group-hover/person:opacity-100"
            title={t`Stop copying ${p.name} on your replies`}
            aria-label={t`Remove ${p.name}`}
            disabled={removing}
            onClick={() => void remove(p.address)}
            data-testid="participant-remove"
          >
            <X className="size-3" aria-hidden />
          </button>
        )}
      </span>
    );
  };
  return (
    <div
      className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-0.5 border-b px-3 py-1 text-xs"
      data-testid="participants-line"
    >
      {!reply?.to && (
        <span className="text-muted-foreground">
          <Trans>Participants:</Trans>
        </span>
      )}
      {room?.name && showTrust ? (
        <span className="inline-flex items-center gap-1">
          <StakeholderMenu
            kind="room"
            projects={projects}
            entry={room}
            projectId={projectId}
            testId="room"
            heading={
              <>
                <SourceChip attribution={attribution} iconOnly />
                <span className="font-medium text-foreground">{room.name}</span>
                <span>{attribution?.label}</span>
              </>
            }
          >
            <button type="button" className="inline-flex items-center gap-0.5" data-testid="room-chip">
              <SourceChip attribution={attribution} room={room.name} />
              <ChevronDown className="size-3 text-muted-foreground" aria-hidden />
            </button>
          </StakeholderMenu>
          {here?.holdsStakeholder('room', room.channel, room.address) && <StakeholderChip name={here.displayName} />}
        </span>
      ) : (
        <SourceChip attribution={attribution} room={room?.name} />
      )}
      {reply?.to ? (
        <>
          <span className="text-muted-foreground">
            <Trans>To:</Trans>
          </span>
          {person(personAt(reply.to))}
          {reply.cc.length > 0 && (
            <span className="text-muted-foreground">
              <Trans>Cc:</Trans>
            </span>
          )}
          {reply.cc.map((address) => person(personAt(address), true))}
        </>
      ) : (
        // No reply can go out from here, so anybody can be taken off but the last.
        participants.map((p) => person(p, !!reply && participants.length > 1))
      )}
      {conversation.isChannel && <AddPeopleButton conversation={conversation} channelName={attribution?.label} />}
      {others.length > 1 && (
        <button
          type="button"
          className="text-muted-foreground hover:text-foreground hover:underline"
          onClick={() => setGroupOf(others)}
          data-testid="participants-save-group"
        >
          <Trans>Save as group</Trans>
        </button>
      )}
      {end}
      {failure && (
        <p className="w-full text-destructive" role="alert" data-testid="participants-error">
          {failure}
        </p>
      )}
      {contact && <ContactDialog open onClose={() => setContact(null)} person={contact} />}
      {groupOf && <ContactsGroupDialog open initialMembers={groupOf} onOpenChange={(o) => !o && setGroupOf(null)} />}
    </div>
  );
}
