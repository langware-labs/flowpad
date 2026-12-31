/**
 * An invitation to a Flowpad event, and its answer, as the typed values a conversation message carries. Mirrors
 * `flow_sdk/schema/data_spec/event_invite_spec.py`. No React here.
 */
import type {
  CalendarAnswer,
  CalendarAttendee,
  CalendarEntryData,
  ConversationParticipant,
  DataSource,
  FlowMessage,
} from '@sdk';
import { createConversationForShare } from '@sdk/entities/conversation-send';
import { carriedValue, valueAttachment } from '@sdk/entities/flow-message';
import { sendReply } from '@sdk/entities/notifications';

export const EVENT_INVITE_TYPE = 'event_invite';
export const EVENT_ANSWER_TYPE = 'event_answer';

/** Someone on an event: their name, and how Flowpad knows them — an email, else their hub user id. */
export interface InvitedPerson {
  name?: string;
  address: string;
}

export interface EventInvite {
  event_id: string;
  title: string;
  start: string;
  end: string;
  all_day?: boolean;
  location?: string;
  text?: string;
  organizer: InvitedPerson;
  attendees?: InvitedPerson[];
}

/** A Flowpad event's entry: a calendar entry, plus the conversation its invitation was sent in. */
export type FlowEventData = CalendarEntryData & { conversation_id?: string; message_id?: string };

/** The attachment a message carries an invitation, or its answer, in. An event is `<id>@<where it was made>`; the
 *  attachment is named by the id alone — a message's attachments are named by plain ids. */
const carried = (kind: string, eventId: string, value: object) => valueAttachment(kind, eventId.split('@')[0], value);

export const inviteOf = (fm: FlowMessage | null | undefined): EventInvite | null => {
  const value = carriedValue<EventInvite>(fm?.attachment, EVENT_INVITE_TYPE)?.value;
  return value?.event_id && value.start && value.end ? value : null;
};

/** A picked contact as the invitation names them; null for one Flowpad cannot address. */
export function invitedPerson(p: ConversationParticipant): InvitedPerson | null {
  const address = (p.email || '').trim().toLowerCase() || (p.user_id || '').trim();
  return address ? { name: p.name || '', address } : null;
}

/** Start a conversation with the invited people and send the invitation into it. */
export async function sendInvite(
  invite: EventInvite,
  members: ConversationParticipant[],
  text: string,
): Promise<{ conversationId: string; messageId: string }> {
  const { conversation_id: conversationId } = await createConversationForShare({ members, title: invite.title });
  const sent = await sendReply({ conversationId }, text, [], {
    attachment: [carried(EVENT_INVITE_TYPE, invite.event_id, invite)],
  });
  return { conversationId, messageId: sent.id ?? '' };
}

/** Tell an event's guests it is at another time, the way they were invited: the invitation again, with the new
 *  time, in the conversation the first one was sent in — their calendars follow it. Nothing to do for an event
 *  with no guests. */
export async function sendNewTime(entry: { data: FlowEventData }, start: Date, end: Date, text: string): Promise<void> {
  const { conversation_id: conversationId, uid, organizer, attendees = [] } = entry.data;
  if (!conversationId || !uid || !organizer?.address || !attendees.length) return;
  const person = (p: CalendarAttendee): InvitedPerson => ({ name: p.name ?? '', address: p.address ?? '' });
  const invite: EventInvite = {
    event_id: uid,
    title: entry.data.title ?? '',
    start: start.toISOString(),
    end: end.toISOString(),
    ...(entry.data.location ? { location: entry.data.location } : {}),
    organizer: person(organizer),
    attendees: attendees.map(person),
  };
  await sendReply({ conversationId }, text, [], { attachment: [carried(EVENT_INVITE_TYPE, uid, invite)] });
}

/** Answer an invitation on the person's own calendar, and tell the conversation it came in. One the calendar did not
 *  take is told to nobody. */
export async function answerEvent(
  source: DataSource,
  entry: { id: string; data: FlowEventData },
  answer: Exclude<CalendarAnswer, 'none'>,
  text: string,
): Promise<void> {
  if ((await source.answerItem(entry.id, answer)).status === 'held') return;
  const { conversation_id: conversationId, message_id: messageId, uid } = entry.data;
  const mine = (entry.data.attendees ?? []).find((p: CalendarAttendee) => p.me);
  if (!conversationId || !uid || !mine?.address) return;
  await sendReply({ conversationId }, text, [], {
    ...(messageId ? { replyToId: messageId } : {}),
    attachment: [carried(EVENT_ANSWER_TYPE, uid, { event_id: uid, attendee: mine.address, answer })],
  });
}
