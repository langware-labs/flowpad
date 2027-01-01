/**
 * Which help-desk ticket buttons a viewer gets. Affordance only: the hub's policy decides.
 *
 * A ticket is reachable without being in it only as desk staff (the hub's `part_of_access`),
 * so "not in it" IS the staff case: they get the ticket's status button, and may pick the ticket up (or just
 * reply, which picks it up too). A ticket another staffer picked up shows as theirs: it is taken over from the
 * status button or by replying (whoever answered last holds it), not picked up. Closing is the holder's and the
 * desk owner's (`canCloseTicket`); a ticket nobody holds is closed by any of the desk's staff.
 */
/** A staffer's own reply picks the ticket up on the hub, or takes it over; the roster that says so is now stale.
 *  `outside`: they are staff who are not in the ticket. */
export function replyPickedUp(
  outside: boolean,
  lastSenderId: string | null | undefined,
  cloudUserId: string | null | undefined,
) {
  return outside && !!cloudUserId && lastSenderId === cloudUserId;
}

export function ticketAffordances(viewer: {
  helpdesk: boolean;
  cloudUserId: string | null | undefined;
  isOwner: boolean;
  isParticipant: boolean;
  /** Another staffer picked the ticket up. */
  pickedByOther: boolean;
}): { canPickup: boolean; canSettle: boolean } {
  const canPickup =
    viewer.helpdesk && !!viewer.cloudUserId && !viewer.isOwner && !viewer.isParticipant && !viewer.pickedByOther;
  // In the conversation, closing is the desk's: the person who asked sees a conversation, not a ticket to
  // manage. They close their own ticket from their request list (`HelpRequestList`).
  const canSettle = viewer.helpdesk && !viewer.isOwner && (viewer.isParticipant || !!viewer.cloudUserId);
  return { canPickup, canSettle };
}

/** Closing belongs to whoever holds the ticket: other staff take it over first. The desk's owner may close any.
 *  Affordance only -- the hub still accepts a close from any of the desk's staff. */
export function canCloseTicket(viewer: { pickedByOther: boolean; deskOwner: boolean }): boolean {
  return !viewer.pickedByOther || viewer.deskOwner;
}

/** Geometry shared by the ticket actions (the status button and Pick up beside it). Only the
 *  colour differs between them, so a padding or type-scale tweak belongs in one place. */
export const ticketActionClassName =
  'flex h-8 items-center gap-1.5 rounded-md border px-3 text-sm font-medium transition-colors disabled:opacity-50';

export type TicketVerb = 'close' | 'reopen' | 'pickup' | 'return';

/** The hub calls that move a ticket to `target`, in order. A closed ticket is reopened on its way to
 *  either open state; one already there needs nothing. `mine`: the viewer is staff in the ticket. */
export function ticketStatusSteps(
  target: 'waiting' | 'picked' | 'closed',
  now: { closed: boolean; mine: boolean },
): TicketVerb[] {
  if (target === 'closed') return now.closed ? [] : ['close'];
  const steps: TicketVerb[] = now.closed ? ['reopen'] : [];
  if (target === 'picked' && !now.mine) steps.push('pickup');
  if (target === 'waiting' && now.mine) steps.push('return');
  return steps;
}
