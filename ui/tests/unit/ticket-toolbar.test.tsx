// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

import { TicketStatusControl } from '../../src/components/conversation/TicketStatusControl';
import type { TicketFacet } from '../../src/components/conversation/conversation-category';

afterEach(cleanup);

const othersTicket = { state: 'picked', perspective: 'staff', pickedBy: 'Noa' } as TicketFacet;

function closedOption(deskOwner: boolean): HTMLButtonElement {
  render(<TicketStatusControl ticket={othersTicket} mine={false} deskOwner={deskOwner} onChoose={() => {}} />);
  return screen.getByTestId<HTMLButtonElement>('ticket-status-closed');
}

describe('TicketStatusControl — closing a ticket another staffer holds', () => {
  it('is off for staff who do not hold it, and says how to get there', () => {
    const closed = closedOption(false);
    expect(closed.disabled).toBe(true);
    expect(closed.getAttribute('title')).toBe('Take it over first');
  });

  it('is on for the desk owner', () => {
    const closed = closedOption(true);
    expect(closed.disabled).toBe(false);
    expect(closed.getAttribute('title')).toBe('Answered, off the queue');
  });
});
