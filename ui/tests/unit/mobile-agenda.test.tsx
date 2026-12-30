import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { type DataSource, SourceItem } from '@sdk';
import { toEntry } from '@src/components/calendar-view/calendar-entries';
import { sendInvite } from '@src/components/calendar-view/event-invite';
import { MobileAgenda } from '@src/components/calendar-view/MobileAgenda';
import { NewEventDialog } from '@src/components/calendar-view/NewEventDialog';

vi.mock('@sdk/react/hooks', async (orig) => ({
  ...await orig<typeof import('@sdk/react/hooks')>(),
  useAuth: () => ({}),
}));
vi.mock('@src/hooks/use-mobile', () => ({ useIsMobile: () => true }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({}) }));
vi.mock('@src/components/contact-picker/ContactPicker', () => ({
  ContactPicker: ({ onChange }: { onChange: (guests: { email: string }[]) => void }) => (
    <button onClick={() => onChange([{ email: 'guest@example.test' }])}>Add guest</button>
  ),
}));
vi.mock('@src/components/calendar-view/event-invite', async (orig) => ({
  ...await orig<typeof import('@src/components/calendar-view/event-invite')>(),
  sendInvite: vi.fn(),
}));

afterEach(cleanup);

const at = (day: number, hour = 0) => new Date(2026, 11, day, hour);

it('Day shows an overnight event through its exclusive end and follows the chosen date', () => {
  const overnight = (title: string, end: Date) => toEntry(new SourceItem({
    id: crypto.randomUUID(), data_source_id: 'calendar', data: { title, start: at(15, 23).toISOString(), end: end.toISOString() },
  }))!;
  const active = overnight('active', at(16, 1));
  const show = vi.fn();
  const open = vi.fn();
  render(<MobileAgenda view="day" day={at(16)} today={at(16)} weekStart={1}
    rows={[active, overnight('ended', at(16))]} onOpen={open} onShow={show} />);
  fireEvent.click(screen.getByTestId('calendar-entry-row'));
  expect(open).toHaveBeenCalledWith(active);
  fireEvent.click(screen.getByText('17'));
  expect(show).toHaveBeenCalledWith('day', at(17));
});

it('removes a failed invitation but never repeats an invitation sent before linking failed', async () => {
  const calendar = {
    createItem: vi.fn().mockResolvedValue({ origin: { key: 'event' }, item_id: 'item' }),
    deleteItem: vi.fn().mockResolvedValue(undefined),
    updateItem: vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined),
  };
  vi.mocked(sendInvite).mockRejectedValueOnce(new Error('send failed')).mockResolvedValue({ conversationId: 'chat', messageId: 'message' });
  const created = vi.fn();
  render(<NewEventDialog calendar={calendar as unknown as DataSource} start={at(16, 12)} onCreated={created} onClose={vi.fn()} />, { wrapper: MemoryRouter });
  fireEvent.change(screen.getByTestId('new-event-title'), { target: { value: 'Review' } });
  fireEvent.click(screen.getByText('Add guest'));
  fireEvent.click(screen.getByTestId('new-event-create'));
  expect(await screen.findByRole('alert')).toHaveTextContent('send failed');
  expect(calendar.deleteItem).toHaveBeenCalledWith('item');
  expect(created).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId('new-event-create'));
  fireEvent.click(await screen.findByText('Retry link'));
  await waitFor(() => expect(created).toHaveBeenCalledWith('item', '2026-12-16'));
  expect(calendar.createItem).toHaveBeenCalledTimes(2);
  expect(sendInvite).toHaveBeenCalledTimes(2);
  expect(calendar.updateItem).toHaveBeenCalledTimes(2);
});
