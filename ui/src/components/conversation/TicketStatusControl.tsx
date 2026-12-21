import { t } from '@lingui/core/macro';
import { cn } from '@src/lib/utils';
import { StatusSwitchBar, type StatusSwitchOption } from './StatusSwitchBar';
import { ticketChip, type TicketFacet, type TicketState } from './conversation-category';
import { canCloseTicket } from './ticket-affordances';

/**
 * A help desk ticket's status, as the button desk staff change it from: it wears the same label and
 * colour as the ticket's chip in the StreamInbox list, and shows the three states a ticket can be moved to as one bar, as a task's status does.
 */
export function TicketStatusControl({
  ticket,
  mine,
  deskOwner,
  busy,
  onChoose,
}: {
  ticket: TicketFacet;
  /** The viewer is one of the staff in the ticket. */
  mine: boolean;
  /** The viewer owns the desk: they may close a ticket another staffer holds (`canCloseTicket`). */
  deskOwner: boolean;
  busy?: boolean;
  onChoose: (target: TicketState) => void;
}) {
  const chip = ticketChip(ticket);
  if (!chip) return null;
  // Someone else's ticket is theirs to hand back and to close: the viewer takes it over first.
  const othersTicket = ticket.state === 'picked' && !mine;
  const canClose = canCloseTicket({ pickedByOther: othersTicket, deskOwner });
  const options: StatusSwitchOption<TicketState>[] = [
    { value: 'waiting', label: t`Not picked up`, title: t`Back to the desk queue`, disabled: busy || othersTicket },
    {
      value: 'picked',
      // Lit, it names who holds the ticket, as its chip does.
      label: busy && ticket.state === 'picked' ? t`Saving…` : ticket.state === 'picked' ? chip.label : t`Picked up`,
      title: othersTicket ? t`Take it over — they leave the ticket` : t`You are answering it`,
      disabled: busy,
    },
    {
      value: 'closed',
      label: t`Closed`,
      title: canClose ? t`Answered, off the queue` : t`Take it over first`,
      disabled: busy || !canClose,
    },
  ];
  // The same bar a task's status wears (`TaskStatusSwitch`); the lit state keeps the ticket chip's colour.
  return (
    <StatusSwitchBar
      options={options}
      value={ticket.state}
      litClassName={cn('border', chip.className)}
      onPick={(v) => {
        if (v !== ticket.state || othersTicket) onChoose(v);
      }}
      ariaLabel={t`Ticket status`}
      testId="ticket-status-switch"
    />
  );
}
