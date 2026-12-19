// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { TicketStatusControl } from '../../src/components/conversation/TicketStatusControl';
import type { TicketFacet } from '../../src/components/conversation/conversation-category';

afterEach(cleanup);

const othersTicket = { state: 'picked', perspective: 'staff', pickedBy: 'Noa' } as TicketFacet;

async function closedOption(deskOwner: boolean) {
  render(<TicketStatusControl ticket={othersTicket} mine={false} deskOwner={deskOwner} onChoose={() => {}} />);
  await userEvent.click(screen.getByTestId('ticket-status-button'));
  return screen.getByTestId('ticket-status-closed');
}

describe('TicketStatusControl — closing a ticket another staffer holds', () => {
  it('is off for staff who do not hold it, and says how to get there', async () => {
    const closed = await closedOption(false);
    expect(closed.getAttribute('aria-disabled')).toBe('true');
    expect(closed.textContent).toContain('Take it over first');
  });

  it('is on for the desk owner', async () => {
    const closed = await closedOption(true);
    expect(closed.getAttribute('aria-disabled')).toBeNull();
    expect(closed.textContent).toContain('Answered, off the queue');
  });
});
