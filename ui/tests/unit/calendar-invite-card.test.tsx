/**
 * A channel message carrying a calendar invite shows the event, and Yes / No / Maybe only where the
 * channel answers invites (`ChannelSpec.answers_invites`) and the calendar is a REQUEST.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

const ICS = (method: string) =>
  [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    `METHOD:${method}`,
    'BEGIN:VEVENT',
    'UID:1@example.com',
    'DTSTART:20261203T050000Z',
    'DTEND:20261203T053000Z',
    'SUMMARY:Voyage planning',
    'ORGANIZER:mailto:chair@example.com',
    'END:VEVENT',
    'END:VCALENDAR',
  ].join('\r\n');
let content = ICS('REQUEST');
vi.mock('@src/hooks/use-fs-ref-content', () => ({
  useFSRefContent: () => ({ content, isLoading: false, loadError: null, isMissing: false }),
}));

import { CalendarInviteCard } from '@src/components/conversation/CalendarInviteCard';
import { AnswerRow } from '@src/components/ics-viewer/AnswerRow';

const message = (answerInvite = vi.fn((_answer: string) => Promise.resolve())) =>
  ({
    id: 'f0f0f0f0-0000-4000-8000-000000000001',
    rsvp: '',
    answerInvite,
  }) as never;

describe('CalendarInviteCard', () => {
  afterEach(() => {
    cleanup();
    content = ICS('REQUEST');
  });

  it('shows the event, and the answers only on a channel that answers invites', async () => {
    const { rerender } = render(<CalendarInviteCard fm={message()} file="data/invite.ics" canAnswer={false} />);
    await waitFor(() => expect(screen.getByText('Voyage planning')).toBeTruthy());
    expect(screen.queryByTestId('calendar-invite-accepted')).toBeNull();
    rerender(<CalendarInviteCard fm={message()} file="data/invite.ics" canAnswer />);
    expect(screen.getByTestId('calendar-invite-accepted')).toBeTruthy();
  });

  it('a click sends that answer and marks it; a refusal says why', async () => {
    const answerInvite = vi.fn((_answer: string) => Promise.resolve());
    render(<CalendarInviteCard fm={message(answerInvite)} file="data/invite.ics" canAnswer />);
    fireEvent.click(await screen.findByTestId('calendar-invite-tentative'));
    await waitFor(() =>
      expect(screen.getByTestId('calendar-invite-tentative').getAttribute('aria-pressed')).toBe('true'),
    );
    expect(answerInvite).toHaveBeenCalledWith('tentative');

    answerInvite.mockRejectedValueOnce(new Error('this invite does not list you as an attendee'));
    fireEvent.click(screen.getByTestId('calendar-invite-declined'));
    expect((await screen.findByTestId('calendar-invite-error')).textContent).toContain('does not list you');

    // The server's own words, never the status line its error carries.
    const refused = Object.assign(new Error('Request failed with status code 422'), {
      response: { status: 422, data: { message: 'You are not invited to this meeting' } },
    });
    answerInvite.mockRejectedValueOnce(refused);
    fireEvent.click(screen.getByTestId('calendar-invite-declined'));
    await waitFor(() =>
      expect(screen.getByTestId('calendar-invite-error').textContent).toBe('You are not invited to this meeting'),
    );
  });

  it('a calendar that is not a request (a reply, a cancel) has nothing to answer', async () => {
    content = ICS('REPLY');
    render(<CalendarInviteCard fm={message()} file="data/invite.ics" canAnswer />);
    await waitFor(() => expect(screen.getByText('Voyage planning')).toBeTruthy());
    expect(screen.queryByTestId('calendar-invite-accepted')).toBeNull();
  });
});

describe('AnswerRow', () => {
  afterEach(cleanup);

  it('on a repeating meeting an answer asks: this event, or all of them', async () => {
    const onAnswer = vi.fn(() => Promise.resolve());
    render(<AnswerRow answer="accepted" repeats onAnswer={onAnswer} />);
    await userEvent.click(screen.getByTestId('calendar-invite-accepted'));
    expect(onAnswer).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByTestId('calendar-invite-accepted-all'));
    expect(onAnswer).toHaveBeenLastCalledWith('accepted', true);
    await userEvent.click(screen.getByTestId('calendar-invite-declined'));
    await userEvent.click(await screen.findByTestId('calendar-invite-declined-one'));
    expect(onAnswer).toHaveBeenLastCalledWith('declined', false);
  });
});
