import { useMemo, useRef } from 'react';
import { useLingui } from '@lingui/react/macro';
import {
  answerInvitation,
  Conversation,
  ExpressionNode,
  FlowMessage,
  Invitation,
  isInvitationGoneError,
  QueryFilter,
  QueryRequest,
} from '@sdk';
import { attachmentFileName } from '@sdk/entities/flow-message';
import flowpadIcon from '@src/assets/flowpad-icon.png';
import type { CalendarEntry } from '@src/components/calendar-view/calendar-entries';
import { type FlowEventData, inviteOf } from '@src/components/calendar-view/event-invite';
import { usePeople, writerOf } from '@src/components/contacts/person';
import {
  type ChannelAttribution,
  SourceChip,
  useChannelAttribution,
} from '@src/components/conversation/channel-attribution';
import { inviteFromMessage, inviteTypeLabel, type InviteView } from '@src/components/conversation/InviteCard';
import { labelLinks, markdownToPlain } from '@src/components/conversation/message-markdown';
import { attachmentSummary } from '@src/components/conversation/useAttachments';
import { useEntityBatchState } from '@src/components/entity-batch/EntityBatchHydrator';
import { useUnthreadedInvites } from '@src/components/stream-inbox-view/MembershipInvitations';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useMyEmail } from '@src/hooks/use-my-email';
import { DockPointer } from '@src/navigation/DockPointer';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import type { NeedsYouItem } from './item';
import { dueFirst, putOff, type Marks } from './use-marks';
import { useSay } from './use-say';

const NONE: Conversation[] = [];
type Dated = NeedsYouItem & { at?: string | Date | null };
/** A conversation's mark is on its TypeId. */
const THREAD = `${Conversation.type}-`;

/** The conversations the backend says wait for the user (`Conversation.needs_you_message`), newest first. */
const WAITING = new QueryRequest({
  type: Conversation.type,
  scope: [],
  name: 'conversations:needs-you',
  query: new QueryFilter({
    match: new ExpressionNode({ op: '$GT', operands: ['needs_you_message', ''] }),
    order_by: { latest_message_at: 'desc' },
  }),
});

/** A mail that carries the invitation of one of these events: Calendar lists it, with its answers. */
const announces = (message: FlowMessage, title: string, events: CalendarEntry[]): boolean => {
  const sent = inviteOf(message);
  if (sent) return events.some(({ data }) => data.uid === sent.event_id);
  const invites = (message.attachment ?? []).some((a) => /\.ics$/i.test(attachmentFileName(a) ?? ''));
  return invites && events.some(({ data }) => !!data.title && title.includes(data.title));
};

function ChannelMark({ attribution }: { attribution: ChannelAttribution | null }) {
  if (attribution) return <SourceChip attribution={attribution} iconOnly />;
  return <img src={flowpadIcon} alt="" title="Flowpad" className="h-3.5 w-3.5 shrink-0 object-contain" />;
}

/**
 * The messages that wait for the person: which ones is the backend's one rule (`docs/needs-you.md`). One about a task
 * or an event that has its own list is left to that list.
 */
export function useMessageItems(
  marks: Marks,
  now: Date,
  conversationIds: string[],
  events: CalendarEntry[],
): NeedsYouItem[] {
  const { t } = useLingui();
  const navigation = useNavigationActions();
  const known = usePeople();
  const say = useSay();
  const { attributionForConversation } = useChannelAttribution();
  const { data: waiting = NONE } = useEntitiesQuery<Conversation>(WAITING);
  // One its reminder brought back is listed though it was read since: its mark says which message it was.
  const dueIds = useMemo(
    () => [...marks.values()].filter((m) => m.due && m.target?.startsWith(THREAD)).map((m) => m.target!.slice(THREAD.length)),
    [marks],
  );
  const due = useEntityBatchState<Conversation>(Conversation.type, dueIds).data;
  const listed = useMemo(() => {
    const ids = new Set(waiting.map((conv) => conv.id));
    return [...waiting, ...due.filter((conv) => !ids.has(conv.id))].map((conv) => ({
      conv,
      id: conv.needs_you_message || marks.get(THREAD + conv.id)?.basis || '',
    }));
  }, [waiting, due, marks]);
  const messageIds = useMemo(() => listed.flatMap(({ id }) => id || []), [listed]);
  const batch = useEntityBatchState<FlowMessage>(FlowMessage.type, messageIds);
  // One new id asks for all of them again: until they are here, the list keeps what it has.
  const held = useRef(batch.data);
  if (batch.settled) held.current = batch.data;
  const messages = held.current;
  const invites = useUnthreadedInvites(useMyEmail());

  return useMemo(() => {
    const taken = new Set([...conversationIds, ...events.map(({ data }) => (data as FlowEventData).conversation_id)]);
    const byId = new Map(messages.map((message) => [message.id, message]));

    const answersTo = (invite: InviteView, putAway: () => Promise<unknown>) => {
      const give = (answer: 'accept' | 'decline') => async () => {
        // One the sender took back leaves the list too.
        await answerInvitation(invite.invitationId, answer).catch((err: unknown) => {
          if (!isInvitationGoneError(err)) throw err;
        });
        await putAway();
      };
      return [
        { label: t`Accept`, run: give('accept') },
        { label: t`Decline`, run: give('decline') },
      ];
    };
    const inviteLine = ({ opens, targetType, targetName }: InviteView) => {
      const noun = inviteTypeLabel(opens?.type ?? targetType).toLowerCase();
      const name = opens ? opens.name : targetName;
      return name ? t`Invites you to the ${noun} "${name}".` : t`Invites you to a ${noun}.`;
    };

    const threads = listed.flatMap(({ conv, id }): Dated[] => {
      const message = byId.get(id);
      if (!message || taken.has(conv.id) || announces(message, conv.title ?? '', events)) return [];
      const target = THREAD + conv.id;
      if (marks.get(target)?.hides(id, now)) return [];
      const invite = message.invite?.state === 'pending' ? inviteFromMessage(message.invite) : null;
      const who = writerOf(known, message, conv).name || t`Someone`;
      const room = conv.room?.name;
      const name = room ? t`${who} in ${room}` : who;
      const off = putOff(marks, target, id, { name });
      return [
        {
          at: message.occurredAt,
          key: conv.id,
          mark: <ChannelMark attribution={attributionForConversation(conv)} />,
          name,
          line: invite ? inviteLine(invite) : markdownToPlain(labelLinks(message.text || attachmentSummary(message))),
          when: formatTimeAgoShort(message.occurredAt),
          open: () => navigation.openDock(DockPointer.forConversation(conv.id)),
          answers: invite ? answersTo(invite, off.dismiss) : [],
          reply: invite
            ? undefined
            : async (text) => {
                await say(conv.id, text, conv.isChannel);
                // The answer shows in the conversation only once the channel has it.
                await off.dismiss();
              },
          ...off,
        },
      ];
    });

    const unthreaded = invites.flatMap((invite): Dated[] => {
      const target = `${Invitation.type}-${invite.invitationId}`;
      if (invite.state !== 'pending' || marks.get(target)?.hides('', now)) return [];
      const name = invite.senderName || t`Someone`;
      const off = putOff(marks, target, '', { name });
      return [
        {
          at: invite.sentAt,
          key: invite.invitationId,
          mark: <ChannelMark attribution={null} />,
          name,
          line: inviteLine(invite),
          when: formatTimeAgoShort(invite.sentAt),
          open: () => navigation.openDock(DockPointer.forStreamInbox()),
          answers: answersTo(invite, off.dismiss),
          ...off,
        },
      ];
    });
    const time = ({ at }: Dated) => new Date(at ?? 0).getTime();
    return dueFirst([...threads, ...unthreaded].sort((a, b) => time(b) - time(a)));
  }, [
    listed,
    messages,
    invites,
    conversationIds,
    events,
    marks,
    now,
    known,
    say,
    attributionForConversation,
    navigation,
    t,
  ]);
}
