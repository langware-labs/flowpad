/**
 * The one timeline of a help-desk ticket page: the ticket's messages (the customer side) and its team
 * conversation's (the team side), laid out so every row is a moment in time.
 */
import type { ConversationParticipant } from '@sdk/entities/conversation';
import { ticketSenderId } from '@sdk/models/MessageSender';
import { participantLabelByUserId } from './participant-display';

export type TicketSide = 'customer' | 'team';

interface TimelineItem {
  key: string;
  sortAt: number;
}

interface SideFeed {
  items: TimelineItem[];
  /** This side has older messages it has not loaded. */
  hasOlder: boolean;
  /** False while this side has not answered yet; absent means it has. */
  loaded?: boolean;
}

interface TicketTimeline {
  /** The grid row (1-based) of each item, by `<side>:<key>`; an item not listed is not drawn yet. */
  rowOf: Map<string, number>;
  /** Where the team wrote while the customer side was quiet: the row their run starts on, and how many notes. */
  teamRuns: { row: number; count: number }[];
  /** Both sides have answered. The ticket's own messages do not wait for it: they are on this machine, while the
   *  team side asks the hub, and a slow hub left the whole page blank. Its notes take their rows when they come. */
  ready: boolean;
}

export const timelineKey = (side: TicketSide, key: string) => `${side}:${key}`;

/**
 * Merge both sides by time. Each item takes a row of its own, so a note sits level with the moment it was
 * written. A side that still has older messages to load hides the other side's items from before its oldest
 * loaded one: drawn, they would sit above messages that really came first.
 */
export function ticketTimeline(customer: SideFeed, team: SideFeed): TicketTimeline {
  if (customer.loaded === false) return { rowOf: new Map(), teamRuns: [], ready: false };
  const oldest = (feed: SideFeed) => (feed.hasOlder && feed.items.length ? feed.items[0].sortAt : -Infinity);
  const cut = Math.max(oldest(customer), oldest(team));
  const all = [
    ...customer.items.map((item) => ({ side: 'customer' as const, item })),
    ...team.items.map((item) => ({ side: 'team' as const, item })),
  ]
    .filter(({ item }) => item.sortAt >= cut)
    // Stable: at the same instant the customer's message comes first (it is what a note answers).
    .sort((a, b) => a.item.sortAt - b.item.sortAt);

  const rowOf = new Map<string, number>();
  const teamRuns: { row: number; count: number }[] = [];
  let previous: TicketSide | null = null;
  all.forEach(({ side, item }, index) => {
    const row = index + 1;
    rowOf.set(timelineKey(side, item.key), row);
    if (side === 'team') {
      if (previous === 'team') teamRuns[teamRuns.length - 1].count += 1;
      else teamRuns.push({ row, count: 1 });
    }
    previous = side;
  });
  return { rowOf, teamRuns, ready: team.loaded !== false };
}

/** What a staffer did at one moment of a ticket. */
export type TicketAct =
  | 'picked_up'
  | 'returned'
  | 'closed'
  | 'reopened'
  | 'solved'
  | 'replied'
  | 'session_asked'
  | 'session_ended';

/** A team-side row, level with its moment: who did it, by real name, and what. */
export interface TicketActivity {
  who: string;
  act: TicketAct;
  /** `session_asked`: the kinds of turn it asked for. */
  kinds?: string[];
  /** `session_asked`: the session is over (its end is folded into its card on the ticket's side). */
  ended?: boolean;
}

/** The real name of who wrote a ticket message, for the team side: the roster, else the desk's staff (whoever returned
 *  the ticket, or never took it, is not in the roster), else this account's own name, else what the wire says. */
export function ticketActorName(
  message: { sender_id?: string | null; sender_name?: string | null },
  known: {
    participants?: ConversationParticipant[] | null;
    staff?: ConversationParticipant[] | null;
    selfIds: readonly string[];
    selfName?: string | null;
  },
): string {
  const id = ticketSenderId(message);
  return (
    participantLabelByUserId(known.participants, id) ||
    participantLabelByUserId(known.staff, id) ||
    (id && known.selfIds.includes(id) ? known.selfName?.trim() : null) ||
    message.sender_name?.trim() ||
    ''
  );
}

/** One item of the ticket's side, as much as its activity row needs. */
export interface ActivitySource {
  /** The item is the requester's own, or nobody's: it has no team row. */
  fromAsker: boolean;
  /** The real name of who did it (the roster, never the desk's name the requester reads). */
  who: string;
  /** `metadata.ticket_event.event`, when the item is a ticket event. */
  ticketEvent?: string | null;
  /** A live-session lifecycle line's event ("ended", …), when it is one. */
  sessionEvent?: string | null;
  /** The item is a live session's card: the kinds of turn it asked for. */
  sessionAsk?: string[] | null;
  /** The live session's card: the session is over. */
  sessionEnded?: boolean;
}

const TICKET_EVENTS: TicketAct[] = ['picked_up', 'returned', 'closed', 'reopened', 'solved'];

/** The team-side row of one ticket item, or null: every act of the desk's side, read from typed fields only. */
export function activityOf(item: ActivitySource): TicketActivity | null {
  if (item.fromAsker) return null;
  if (item.ticketEvent) {
    const act = TICKET_EVENTS.find((e) => e === item.ticketEvent);
    return act ? { who: item.who, act } : null;
  }
  if (item.sessionAsk)
    return { who: item.who, act: 'session_asked', kinds: item.sessionAsk, ended: !!item.sessionEnded };
  if (item.sessionEvent) return item.sessionEvent === 'ended' ? { who: item.who, act: 'session_ended' } : null;
  return { who: item.who, act: 'replied' };
}
