/**
 * A list the provider refused for its sign-in: the field offers that sign-in, and the list comes after it.
 * In a dialog, a click outside an open list closes the list and leaves the dialog.
 */
import '@testing-library/jest-dom/vitest';
import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  connect: vi.fn(),
  done: null as null | ((payload: { provider: string; status: string; requester?: string }) => void),
}));
vi.mock('@sdk/react/hooks', () => ({
  useOAuthFlowComplete: (_provider: string, handler: typeof h.done) => {
    h.done = handler;
  },
}));
vi.mock('@sdk', async (original) => ({
  ...(await original<typeof import('@sdk')>()),
  oauthService: { connect: h.connect },
}));

import { DataSource, FieldType, type DataSourceChoice } from '@sdk';
import { ChoiceField } from '@src/components/data-sources/ChoiceField';
import { Dialog, DialogContent, DialogTitle } from '@src/components/ui/dialog';

const REFUSED = {
  items: [],
  detail: 'Data source error: slack — The Slack sign-in lacks a permission: users:read',
  need: { kind: 'connection', name: 'slack', title: 'Slack', group: '', scopes: ['users:read'] },
};

function Field() {
  const [picked, setPicked] = useState<DataSourceChoice[]>([]);
  return (
    <ChoiceField
      fieldKey="people"
      field={{ type: FieldType.LINES, choices: true } as never}
      provider="slack"
      config={{}}
      picked={picked}
      onPicked={setPicked}
      value="U1"
      fallback={<textarea data-testid="typed" />}
    />
  );
}

const finish = (status: string) => {
  const { requester } = h.connect.mock.calls[0][3] as { requester: string };
  act(() => h.done?.({ provider: 'slack', status, requester }));
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  h.connect.mockReset();
});

it('asks for the missing permission in one click, then shows names, keeping the id typed meanwhile', async () => {
  const choices = vi.spyOn(DataSource, 'choices').mockResolvedValueOnce(REFUSED);
  choices.mockResolvedValue({ items: [{ id: 'U1', name: 'Dana', detail: '' }], detail: '' });
  render(<Field />);

  const button = await screen.findByTestId('ds-choice-connect-people');
  expect(button).toHaveTextContent('Sign in to Slack again');
  expect(screen.getByTestId('typed')).toBeInTheDocument();
  expect(screen.queryByText(/users:read/)).toBeNull();

  fireEvent.click(button);
  expect(h.connect.mock.calls[0]).toMatchObject(['slack', undefined, undefined, { scopes: ['users:read'] }]);
  finish('success');
  await waitFor(() => expect(screen.getByTestId('ds-choice-people')).toHaveTextContent('Dana'));
});

it('says so when the sign-in did not finish, and can be tried again', async () => {
  vi.spyOn(DataSource, 'choices').mockResolvedValue(REFUSED);
  render(<Field />);
  fireEvent.click(await screen.findByTestId('ds-choice-connect-people'));
  finish('error');
  expect(await screen.findByRole('alert')).toHaveTextContent('The sign-in did not finish.');
  expect(screen.getByTestId('ds-choice-connect-people')).toBeEnabled();
});

it('closes only its own list on a click outside it, never the dialog it is in', async () => {
  vi.spyOn(DataSource, 'choices').mockResolvedValue({ items: [{ id: 'U1', name: 'Dana', detail: '' }], detail: '' });
  const onOpenChange = vi.fn();
  render(
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined}>
        <DialogTitle>Slack</DialogTitle>
        <Field />
      </DialogContent>
    </Dialog>,
  );
  fireEvent.click(screen.getByTestId('ds-choice-people'));
  fireEvent.click(await screen.findByTestId('ds-choice-people-U1'));
  // Radix starts listening for a click outside one tick after the list opens.
  await act(() => new Promise((done) => setTimeout(done, 0)));

  fireEvent.pointerDown(document.body);
  await waitFor(() => expect(screen.queryByTestId('ds-choice-people-U1')).toBeNull());
  expect(onOpenChange).not.toHaveBeenCalled();
  expect(screen.getByTestId('ds-choice-people')).toHaveTextContent('Dana');
});
