import { t } from '@lingui/core/macro';
import type { LucideIcon } from 'lucide-react';
import {
  Activity,
  Archive,
  ArchiveRestore,
  CheckSquare,
  CircleCheck,
  Clock,
  LifeBuoy,
  Star,
  Trash2,
  UserCheck,
  Wrench,
} from 'lucide-react';
import { Conversation, FlowMessage, FlowMessageKind, Invitation, isHelpdeskKind } from '@sdk';
import type { EntityMember } from '@sdk/APIEntity';
import { isClosedConversation, isItKind, isMonitoringKind } from '@sdk/entities/conversation';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';

// ── Conversation category — the single source of truth ──────────────────────
// The stream inbox "category" is NOT one axis: a conversation can be helpdesk AND
// archived AND unread at once, and two of the axes (unread, invitation) are
// *viewer-relative* — the same thread is an "Accept" row for the recipient and
// a normal row for the sender. So we derive a small facet struct (centralizing
// what StreamInboxView and RecentConversationsStrip each used to derive separately)
// plus a priority-collapsed `primary` for the cases that need one value.
//
// This is derived view-model logic, NOT persisted state — `kind` and
// `archived_at` are the only stored fields; everything else is computed here.

export interface CategoryInputs {
  conv: Conversation;
  /** First message — used only to detect `kind === 'invitation'`. */
  firstMessage?: FlowMessage | null;
  /** Latest message — the unread fallback on a hub runtime only (see `isUnread`). */
  latestMessage?: FlowMessage | null;
  /** Latest pointer ts (from `conversationMessageIds`). Used for the archived
   *  comparison so we don't race the async FlowMessage fetch — the pointer
   *  lands with the conversation entity, the FM entity arrives later. */
  latestPtrTs?: string | null;
  /** Invitation entity off the first message's context (if any). */
  invitation?: Invitation | null;
  /** The local viewer — invitation/ownership/unread are relative to this.
   *  Both ids are needed: a message's `sender_id` is stamped with the cloud
   *  user id when logged in, the local desktop user id otherwise. */
  viewer: { email: string; cloudUserId: string | null; localUserId: string | null };
  /** Force the staff perspective — a row delivered by a help desk SOURCE is staff's by
   *  construction. Omitted: derived from `initiated_by` against the viewer. */
  staffView?: boolean;
  /** Staff user ids in the ticket, from the desk pool row (`picked_up_by`). Supplements
   *  the roster, which a staff-side row may not carry. */
  pickedUpBy?: string[] | null;
  /** The live roster, when the caller holds a fresher one than `conv.members`. */
  members?: EntityMember[] | null;
}

// ── Ticket state — waiting / picked / closed ─────────────────────────────────
// Closed wins (a reply to a closed ticket keeps it closed). Otherwise a ticket is
// picked once someone OTHER than the requester is in it — on a help desk ticket the
// roster is the requester plus the staff who picked it up.

export type TicketState = 'waiting' | 'picked' | 'closed';

export interface TicketStateInputs {
  status?: string | null;
  /** The requester's user id (the hub's `initiated_by`). */
  initiatedBy?: string | null;
  members?: EntityMember[] | null;
  /** Staff ids from the desk pool row, when the caller has one. */
  pickedUpBy?: string[] | null;
  /** The hub's word that someone picked it up — all a requester gets: their roster is masked. */
  staffed?: boolean | null;
}

/** The staff members of a ticket: everyone on the roster who is not the requester. */
export function ticketStaff(inp: TicketStateInputs): EntityMember[] {
  const requester = inp.initiatedBy || null;
  const staff = (inp.members ?? []).filter(
    (m) => !!m?.user_id && m.user_id !== requester && !m.roles?.includes('owner'),
  );
  for (const id of inp.pickedUpBy ?? []) {
    if (id && id !== requester && !staff.some((m) => m.user_id === id)) staff.push({ user_id: id });
  }
  return staff;
}

/** Pure: the state chip a help desk ticket wears. */
export function ticketState(inp: TicketStateInputs): TicketState {
  if (isClosedConversation(inp.status)) return 'closed';
  return inp.staffed || ticketStaff(inp).length > 0 ? 'picked' : 'waiting';
}

export interface TicketFacet {
  state: TicketState;
  perspective: 'requester' | 'staff';
  /** Staff view of a picked ticket: `'you'` when the viewer picked it, else the picker's
   *  name (null when the roster names nobody). */
  pickedBy: string | null;
  /** Full days the requester has waited for the viewer, who holds the ticket; 0 or absent: not a day yet. */
  waitingDays?: number;
}

/** A conversation a help desk SOURCE delivered: the viewer is desk staff on it, whatever its messages say. */
export function isDeskTicket(conv: Pick<Conversation, 'channel'> | null | undefined): boolean {
  return conv?.channel === 'helpdesk';
}

/** The desk chip's label from the desk (source) name: "GTM Studio" → "GTM Studio help desk",
 *  "Flowpad Support" → "Flowpad help desk". */
export function deskChipLabel(deskName: string): string {
  const base = deskName
    .trim()
    .replace(/\s+(support|help\s*desk|helpdesk)$/i, '')
    .trim();
  return base ? t`${base} help desk` : t`Help desk`;
}

export interface ConversationFacets {
  kind: 'direct' | 'helpdesk' | 'it' | 'monitoring';
  /** Viewer is the pending recipient of an unaccepted invitation. */
  isInvitation: boolean;
  /** `archived_at` is set and not yet revived by newer activity. */
  isArchived: boolean;
  /** Latest RECEIVED message is unread (invitation rows count as unread).
   *  Viewer-relative: a self-sent latest message never makes the row unread. */
  isUnread: boolean;
  /** Help desk tickets only: the waiting / picked / closed state, viewer-relative label inputs. */
  ticket?: TicketFacet;
}

/** Derive the category facets for a conversation row. Pure — no hooks, safe to
 *  call anywhere in a component (it is not a React hook). */
export function conversationFacets(inp: CategoryInputs): ConversationFacets {
  const { conv, firstMessage, latestMessage, latestPtrTs, invitation, viewer } = inp;

  const kind = isHelpdeskKind(conv.kind)
    ? 'helpdesk'
    : isItKind(conv.kind)
      ? 'it'
      : isMonitoringKind(conv.kind)
        ? 'monitoring'
        : 'direct';

  // Invitation — viewer-relative. The first message stays `kind === invitation`
  // forever, so the sender (and everyone post-accept) must see a normal row;
  // only the still-pending *recipient* gets the invitation treatment.
  const myEmail = (viewer.email || '').trim().toLowerCase();
  const recipientEmail = (invitation?.recipient_email || '').trim().toLowerCase();
  const isInvitation =
    firstMessage?.kind === FlowMessageKind.INVITATION &&
    !invitation?.accepted &&
    !!myEmail &&
    myEmail === recipientEmail;

  // Archived — `archived_at` stamp, revived when a message newer than the stamp
  // arrives. Compare against the pointer ts (not the FM) to avoid the fetch race.
  const archivedAt = conv.archived_at ? new Date(conv.archived_at).getTime() : null;
  const latestTime = latestPtrTs ? new Date(latestPtrTs).getTime() : 0;
  const isArchived = archivedAt !== null && !Number.isNaN(archivedAt) && latestTime <= archivedAt;

  // Unread — the backend owns it. The desktop stamps `conv.is_unread` from the one
  // rule the badge also counts with (`stream_inbox.conversation_unread_count`: drafts,
  // self-sent and agent replies excluded), so the row renders that answer rather
  // than a second copy of the rule that can drift. A hub runtime has no per-viewer
  // read projection yet (docs/hub-rest-consolidation.md §1): its rows arrive without
  // the field and fall back to the latest message and its read receipt, which names no
  // reader: it is the viewer's own only when nobody else could have read the message.
  // Invitation rows carry a CTA, so they are unread either way.
  const writer = latestMessage ? senderOf(latestMessage) : null;
  const members = inp.members ?? conv.members ?? [];
  const readHere =
    latestMessage?.is_read ||
    (latestMessage?.delivery_status === 'received' &&
      members.length > 0 &&
      members.every((m) => isViewer(m.user_id, viewer) || m.user_id === writer?.id));
  const hubUnread = !!latestMessage && !readHere && !authoredBy(writer, [viewer.cloudUserId, viewer.localUserId]);
  const isUnread = isInvitation || (conv.is_unread ?? hubUnread);

  let ticket: TicketFacet | undefined;
  if (kind === 'helpdesk' || inp.staffView) {
    const tin: TicketStateInputs = {
      status: conv.status,
      initiatedBy: conv.initiated_by ?? null,
      members: inp.members ?? conv.members ?? [],
      // The hub computes these on the ticket itself. A requester's `picked_up_by` is masked empty,
      // so `staffed` is how their side learns a staffer joined; a pool row may supplement the ids.
      pickedUpBy: inp.pickedUpBy ?? conv.picked_up_by ?? null,
      staffed: conv.staffed ?? null,
    };
    const state = ticketState(tin);
    const staffView = inp.staffView ?? (!!conv.initiated_by && !isViewer(conv.initiated_by, viewer));
    let pickedBy: string | null = null;
    if (staffView && state !== 'waiting') {
      const staff = ticketStaff(tin);
      const mine = staff.find((m) => isViewer(m.user_id, viewer));
      const other = staff.find((m) => m.name || m.email);
      pickedBy = mine ? 'you' : other?.name || other?.email || null;
    }
    const waitingDays = pickedBy === 'you' && state === 'picked' ? daysSince(conv.waiting_since) : 0;
    ticket = { state, perspective: staffView ? 'staff' : 'requester', pickedBy, waitingDays };
  }

  return { kind, isInvitation, isArchived, isUnread, ticket };
}

// ── Recency sort — shared by StreamInboxView + RecentConversationsStrip ────────────
// Newest message first (`Conversation.recency`), with a STABLE `id` tiebreaker. Without the
// tiebreaker, rows with equal or missing times fall back to the input
// order — which is the server's non-deterministic result order — so the list
// re-shuffled between fetches (i.e. on every stream inbox open). The tiebreaker makes
// the sort a total order, so equal-timestamp rows keep a fixed position.
export function compareConversationsByRecency(a: Conversation, b: Conversation): number {
  const ta = a.recency ? new Date(a.recency).getTime() : 0;
  const tb = b.recency ? new Date(b.recency).getTime() : 0;
  if (tb !== ta) return tb - ta;
  return (a.id ?? '').localeCompare(b.id ?? '');
}

// ── Chips — a per-row category label ─────────────────────────────────────────
// Chips can co-occur (a helpdesk row can also be archived), so this returns a
// list. Invitation rows keep their existing row treatment (violet left border +
// MailPlus + Accept), so they get no chip here.

export interface ChipSpec {
  key: string;
  icon: LucideIcon;
  label: string;
  /** Tone classes layered over the compact Badge in CategoryChips. */
  className: string;
}

export const VIOLET_CHIP = 'border-violet-500/40 bg-violet-500/15 text-violet-600 dark:text-violet-400';
export const MUTED_CHIP = 'border-border/60 bg-muted text-muted-foreground';
const SKY_CHIP = 'border-sky-500/40 bg-sky-500/15 text-sky-700 dark:text-sky-300';

/** The hub keys a graph's messages and membership by typed id, and a person's by bare id. */
export function conversationSenderId(userId: string | undefined, principal?: Record<string, unknown> | null) {
  if (userId && principal?.type === 'context_graph' && principal.id === userId) return `context_graph-${userId}`;
  return userId ?? null;
}

/** Whether `senderId` is the viewer. BOTH ids count: a locally written row is
 *  stamped with the desktop user id, a hub-mirrored row with the cloud user id,
 *  and the same person owns both — a message of mine that came back through the
 *  hub must not read as somebody else's. */
export function isViewer(senderId: string | null | undefined, viewer: CategoryInputs['viewer']): boolean {
  return !!senderId && (senderId === viewer.cloudUserId || senderId === viewer.localUserId);
}

export const AMBER_CHIP = 'border-amber-500/40 bg-amber-500/15 text-amber-700 dark:text-amber-300';
export const EMERALD_CHIP = 'border-emerald-500/50 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300';

/** The state chip for a ticket facet, or none. Pick-up is the desk's own business: the requester sees a
 *  conversation someone answers, so their side shows only that a ticket was closed. */
export function ticketChip(tk: TicketFacet): ChipSpec | null {
  if (tk.state === 'closed')
    return { key: 'ticket-closed', icon: CircleCheck, label: t`Closed`, className: MUTED_CHIP };
  if (tk.perspective !== 'staff') return null;
  if (tk.state === 'waiting')
    return { key: 'ticket-waiting', icon: Clock, label: t`Not picked up`, className: AMBER_CHIP };
  const by = tk.pickedBy;
  const label = !by ? t`Picked up` : by === 'you' ? t`Picked up by you` : t`Picked up by ${by}`;
  return { key: 'ticket-picked', icon: UserCheck, label, className: EMERALD_CHIP };
}

const DAY_MS = 24 * 60 * 60 * 1000;

function daysSince(time: string | null | undefined): number {
  const at = time ? new Date(time).getTime() : NaN;
  return Number.isNaN(at) ? 0 : Math.max(0, Math.floor((Date.now() - at) / DAY_MS));
}

/** A ticket's chip in a list: the viewer's own ticket says when its customer has waited a day for them, which the
 *  ticket's status (`ticketChip`) does not. */
export function ticketListChip(tk: TicketFacet): ChipSpec | null {
  const days = tk.waitingDays;
  return days
    ? { key: 'ticket-waiting', icon: Clock, label: t`Waiting for you · ${days} d`, className: AMBER_CHIP }
    : ticketChip(tk);
}

export function chipsFor(f: ConversationFacets): ChipSpec[] {
  const chips: ChipSpec[] = [];
  if (f.kind === 'helpdesk') {
    // The asker reads it as the help desk answering them; the desk's own rows name it Support.
    const label = f.ticket?.perspective === 'staff' ? t`Support` : t`Help desk`;
    chips.push({ key: 'helpdesk', icon: LifeBuoy, label, className: VIOLET_CHIP });
  }
  if (f.kind === 'it') {
    chips.push({ key: 'it', icon: Wrench, label: t`IT`, className: SKY_CHIP });
  }
  if (f.kind === 'monitoring') {
    chips.push({ key: 'monitoring', icon: Activity, label: t`Monitoring`, className: AMBER_CHIP });
  }
  // The asker's side is just a conversation: the queue state is the desk's to show, not theirs.
  const state = f.ticket && f.ticket.perspective === 'staff' ? ticketListChip(f.ticket) : null;
  if (state) chips.push(state);
  if (f.isArchived) {
    chips.push({ key: 'archived', icon: Archive, label: t`Archived`, className: MUTED_CHIP });
  }
  return chips;
}

// ── Action strip — descriptor-driven, replaces inline role-branched JSX ───────

export type ActionTone = 'default' | 'destructive';

export interface ActionSpec {
  key: string;
  /** Tooltip + aria-label. */
  label: string;
  onClick: () => void;
  /** `icon` = small hover icon button; `primary` = filled text button (Accept). */
  kind: 'icon' | 'primary';
  icon?: LucideIcon;
  /** Button text for `kind === 'primary'`. */
  text?: string;
  tone?: ActionTone;
  disabled?: boolean;
  /** A toggle that is on (a starred row's star): the icon is drawn filled. */
  active?: boolean;
  testId?: string;
}

/** Handlers + per-row state the row supplies; the spec builder picks which to
 *  surface based on the facets. */
export interface RowActionContext {
  invitationId?: string | null;
  accepting?: boolean;
  /** Resolved up-front so the delete tooltip distinguishes delete/leave/decline. */
  deleteLabel: string;
  /** The conversation is a favorite; absent `onToggleFavorite` = the row offers no star. */
  isFavorited?: boolean;
  onToggleFavorite?: () => void;
  onAccept: () => void;
  onDecline: () => void;
  onToggleRead: () => void;
  onArchive: () => void;
  onUnarchive: () => void;
  onDelete: () => void;
}

export function actionsFor(f: ConversationFacets, ctx: RowActionContext): ActionSpec[] {
  if (f.isInvitation) {
    const specs: ActionSpec[] = [
      {
        key: 'accept',
        kind: 'primary',
        text: ctx.accepting ? 'Accepting…' : 'Accept',
        label: t`Accept`,
        onClick: ctx.onAccept,
        disabled: ctx.accepting || !ctx.invitationId,
        testId: 'stream-inbox-accept-invitation-button',
      },
    ];
    if (ctx.invitationId) {
      specs.push({
        key: 'decline',
        kind: 'icon',
        icon: Trash2,
        tone: 'destructive',
        label: t`Decline (delete) invitation`,
        onClick: ctx.onDecline,
        testId: 'stream-inbox-invitation-delete-button',
      });
    }
    return specs;
  }

  const star: ActionSpec[] = ctx.onToggleFavorite
    ? [
        {
          key: 'favorite',
          kind: 'icon',
          icon: Star,
          active: !!ctx.isFavorited,
          label: ctx.isFavorited ? t`Unstar` : t`Star`,
          onClick: ctx.onToggleFavorite,
          testId: 'stream-inbox-row-favorite',
        },
      ]
    : [];
  return [
    ...star,
    {
      key: 'toggle-read',
      kind: 'icon',
      icon: CheckSquare,
      label: f.isUnread ? 'Mark read' : 'Mark unread',
      onClick: ctx.onToggleRead,
    },
    f.isArchived
      ? {
          key: 'unarchive',
          kind: 'icon',
          icon: ArchiveRestore,
          label: t`Unarchive — back to Stream Inbox`,
          onClick: ctx.onUnarchive,
          testId: 'stream-inbox-row-unarchive-button',
        }
      : {
          key: 'archive',
          kind: 'icon',
          icon: Archive,
          tone: 'destructive',
          label: t`Archive — moves to Archived, kept`,
          onClick: ctx.onArchive,
          testId: 'stream-inbox-row-archive-button',
        },
    {
      key: 'delete',
      kind: 'icon',
      icon: Trash2,
      tone: 'destructive',
      label: ctx.deleteLabel,
      onClick: ctx.onDelete,
      testId: 'stream-inbox-row-delete-button',
    },
  ];
}
