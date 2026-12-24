import { act, cleanup, fireEvent, render, renderHook, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { StreamInboxToolbar, useMobileStreamInboxAction } from '@src/components/stream-inbox-view/MobileStreamInbox';

afterEach(cleanup);

it('reports a filter choice, but reflects only the active view supplied by the dock', () => {
  const onView = vi.fn();
  const props = {
    mobile: true,
    selecting: false,
    filters: null,
    unread: 4,
    onCompose: vi.fn(),
    onView,
    search: '',
    filtered: false,
    onClear: vi.fn(),
    children: 'Desktop controls',
  };
  const view = render(<StreamInboxToolbar {...props} mode="all" onSearch={vi.fn()} />);
  const screen = within(view.container);
  fireEvent.click(screen.getByRole('radio', { name: 'Unread' }));
  expect(onView).toHaveBeenCalledWith('unread');
  expect(screen.getByRole('radio', { name: 'All' }).getAttribute('aria-checked')).toBe('true');
  view.rerender(<StreamInboxToolbar {...props} mode="unread" onSearch={vi.fn()} />);
  expect(screen.getByRole('radio', { name: 'Unread' }).getAttribute('aria-checked')).toBe('true');
  view.rerender(<StreamInboxToolbar {...props} mode="all" />);
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.queryByRole('searchbox')).toBeNull();
  view.rerender(<StreamInboxToolbar {...props} mobile={false} mode="all" onSearch={vi.fn()} />);
  expect(view.container.textContent).toBe('Desktop controls');
});

it('offers undo only after a successful archive and guards against double taps', async () => {
  const restored = Promise.resolve();
  const restore = vi.fn(() => restored);
  const { result } = renderHook(() => useMobileStreamInboxAction(restore));
  await act(() => result.current.run('first', () => Promise.reject(new Error('Offline')), true));
  const view = render(<>{result.current.feedback}</>);
  const screen = within(view.container);
  expect(screen.getByRole('alert').textContent).toBe('Offline');
  expect(screen.queryByText('Undo')).toBeNull();
  const save = vi.fn().mockResolvedValue(undefined);
  await act(async () => {
    await Promise.all([result.current.run('second', save, true), result.current.run('second', save, true)]);
  });
  expect(save).toHaveBeenCalledOnce();
  view.rerender(<>{result.current.feedback}</>);
  await act(async () => {
    fireEvent.click(screen.getByText('Undo'));
    await restored;
  });
  expect(restore).toHaveBeenCalledWith('second');
  expect(result.current.feedback).toBeNull();
});
