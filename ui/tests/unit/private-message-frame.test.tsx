/**
 * A private message in the feed: marked as seen by this person only, read once shown, and one click from
 * being shared with everyone or dismissed. What it is linked to is a panel beside it, closed and opened for all drafts.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PrefKey, instancePreferences, type FlowMessage } from '@sdk';

const { updateMessage, related } = vi.hoisted(() => ({
  updateMessage: vi.fn(() => Promise.resolve(null)),
  related: { rows: [] as unknown[] | null, failed: false, open: vi.fn() },
}));
vi.mock('@src/components/related-items/use-related-items', () => ({ useRelatedItems: () => related }));
vi.mock('@src/components/stream-inbox-view/stream-inbox-api', () => ({ updateMessage }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => () => Promise.resolve({ ok: true }) }));
vi.mock('@sdk/entities/notifications', () => ({ sendToChannel: vi.fn() }));
vi.mock('@src/components/conversation/flow-message-drafts', () => ({ draftFiles: () => Promise.resolve([]) }));
vi.mock('@src/components/tags/MessageTags', () => ({ MessageTags: () => null }));

import { MessageBubble } from '@src/components/conversation/MessageBubble';
import { PrivateMessageFrame } from '@src/components/conversation/PrivateMessageFrame';

afterEach(cleanup);
beforeEach(() => {
  vi.spyOn(instancePreferences as never, '_scheduleFlush').mockImplementation(() => undefined);
  instancePreferences.set(PrefKey.RELATED_DRAFT_CLOSED, false);
  instancePreferences.set(PrefKey.RELATED_DRAFT_HIDDEN, null);
  related.rows = [];
});

const MESSAGE = '11111111-2222-4222-8222-222222222222';
const row = (type: string, name: string) => ({ typeid: `${type}-33333333-2222-4222-8222-222222222222`, type, name, updated: '', worker_type: '' });
const message = () =>
  ({ id: MESSAGE, conversation_id: 'c1', text: 'note', is_read: false, sendDraft: vi.fn(() => Promise.resolve()), delete: vi.fn(() => Promise.resolve()) }) as unknown as FlowMessage;

describe('a private message', () => {
  it('is read once shown, and Share sends the same message', async () => {
    const fm = message();
    const onDone = vi.fn();
    render(<PrivateMessageFrame fm={fm} onDone={onDone}>the message</PrivateMessageFrame>);
    expect(screen.getByTestId('private-message').textContent).toMatch(/^NOTE:Only you can see this.*the message$/);
    expect(updateMessage).toHaveBeenCalledWith(MESSAGE, { is_read: true });
    fireEvent.click(screen.getByTestId('private-message-share'));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(fm.sendDraft).toHaveBeenCalled();
    expect(fm.delete).not.toHaveBeenCalled();
  });

  it('of an automation, says which one before it is read', () => {
    const writtenByAutomation = { trigger_id: 't1', name: 'Invoice helper', action: 'run_script', status: 'done', why: '', run_id: null };
    render(<PrivateMessageFrame fm={{ ...message(), writtenByAutomation } as unknown as FlowMessage}>the message</PrivateMessageFrame>);
    expect(screen.getByTestId('private-message').textContent).toContain('Only you can see this · Automations:Run script:Invoice helper');
  });

  it('Dismiss deletes it and sends nothing', async () => {
    const fm = message();
    render(<PrivateMessageFrame fm={fm}>the message</PrivateMessageFrame>);
    fireEvent.click(screen.getByTestId('private-message-dismiss'));
    await waitFor(() => expect(fm.delete).toHaveBeenCalled());
    expect(fm.sendDraft).not.toHaveBeenCalled();
  });

  it.each([true, false])('its text has the note colour, a standard message does not (private: %s)', (is_private) => {
    const fm = { ...message(), is_private } as unknown as FlowMessage;
    const body = { role: 'sender' as const, content: 'the answer', sender_id: 'u1', timestamp: '2026-12-30T10:00:00.000Z' };
    render(<MemoryRouter><MessageBubble message={body} flowMessage={fm} senderName="Alice" /></MemoryRouter>);
    expect(!!screen.getByText('the answer').closest('.text-amber-900')).toBe(is_private);
  });

  it('shows what it is linked to, and one choice (what to show, closed or open) holds for every draft', async () => {
    related.rows = [row('conversation', 'Where it is'), row('trigger', 'Review a PR'), row('agentic_process', 'The review')];
    render(
      <>
        <PrivateMessageFrame fm={message()}>one</PrivateMessageFrame>
        <PrivateMessageFrame fm={message()}>two</PrivateMessageFrame>
      </>,
    );
    const rows = () => screen.queryAllByTestId('related-row').map((each) => each.textContent);
    expect(rows()).toEqual(['Review a PR', 'The review', 'Review a PR', 'The review']);
    fireEvent.click(screen.getAllByText('Review a PR')[0]);
    expect(related.open).toHaveBeenCalledWith(related.rows[1]);

    await userEvent.click(screen.getAllByTestId('related-filter')[0]);
    await userEvent.click(await screen.findByTestId('related-filter-automations'));
    await userEvent.keyboard('{Escape}');
    expect(rows()).toEqual(['The review', 'The review']);
    act(() => instancePreferences.set(PrefKey.RELATED_DRAFT_HIDDEN, null));
    fireEvent.click(screen.getAllByTestId('related-close')[0]);
    expect(rows()).toEqual([]);
    cleanup();
    render(<PrivateMessageFrame fm={message()}>later</PrivateMessageFrame>);
    expect(rows()).toEqual([]);
    fireEvent.click(screen.getByTestId('private-message-related'));
    expect(rows()).toEqual(['Review a PR', 'The review']);
    expect(screen.queryByTestId('private-message-related')).toBeNull();
  });

  it.each([null, [], [row('conversation', 'Where it is'), row('project', 'Its project')]])('linked to nothing else, it has no panel and no button (%#)', (rows) => {
    related.rows = rows;
    render(<PrivateMessageFrame fm={message()}>the message</PrivateMessageFrame>);
    expect(screen.queryByTestId('related-items')).toBeNull();
    expect(screen.queryByTestId('private-message-related')).toBeNull();
  });
});
