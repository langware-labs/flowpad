import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { dataContext, RuntimeKind } from '@sdk';
import { runtimeCaps } from '@sdk/utils/runtime';
import { AskForHelpDialog } from '@src/components/help/AskForHelpDialog';

const calls = vi.hoisted(() => ({ send: vi.fn(), login: vi.fn(), navigate: vi.fn() }));
vi.mock('@sdk', async (orig) => ({
  ...(await orig<typeof import('@sdk')>()),
  askForHelp: calls.send,
  helpRecipients: () =>
    Promise.resolve({
      desks: [{ kind: 'desk', name: 'Course', desk_project_id: 'course' }],
      default_state: 'known',
      desk_only: true,
    }),
}));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => calls.login }));
vi.mock('@src/notifications', () => ({ navigateTo: calls.navigate, notify: { error: vi.fn() } }));
vi.mock('@src/components/contact-picker/ContactPicker', () => ({ ContactPicker: () => <div>Choose a person</div> }));
vi.mock('@src/components/helpdesk/HelpdeskLoadDialog', () => ({ HelpdeskLoadDialog: () => null }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

it('sends only to the machine desk without asking for a human login or a diagnosis', async () => {
  calls.send.mockResolvedValue({ conversation_id: crypto.randomUUID(), delivery: { failure: { kind: 'signed_out' } } });
  render(
    <AskForHelpDialog
      open
      onOpenChange={() => {}}
      projectId={null}
      initialTitle="Help"
      origin="footer"
      desk={{ kind: 'desk', name: 'Other', desk_project_id: 'other' }}
    />,
  );
  expect(await screen.findByTestId('ask-for-help-desk-course')).toBeChecked();
  expect(screen.queryByTestId('ask-for-help-desk-other')).toBeNull();
  expect(screen.queryByText('Choose a person')).toBeNull();
  expect(screen.queryByTestId('ask-for-help-run-diagnosis')).toBeNull();
  fireEvent.click(screen.getByTestId('vibe-assign-submit'));
  await waitFor(() => expect(calls.navigate).toHaveBeenCalledOnce());
  expect(calls.send.mock.calls[0][0]).toMatchObject({
    recipients: [{ kind: 'desk', desk_project_id: 'course' }],
    diagnose: false,
    text: 'Help',
  });
  expect(calls.login).not.toHaveBeenCalled();
});

it('on the hub it sends the page it was asked from, to a desk only', async () => {
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue(runtimeCaps(RuntimeKind.HUB));
  document.title = 'Agents';
  calls.send.mockResolvedValue({ conversation_id: crypto.randomUUID(), delivery: { failure: null } });
  render(<AskForHelpDialog open onOpenChange={() => {}} projectId={null} initialTitle="Help" origin="footer" />);

  const desk = await screen.findByTestId('ask-for-help-desk-course');
  expect(screen.queryByText('Choose a person')).toBeNull();
  expect(screen.queryByTestId('ask-for-help-run-diagnosis')).toBeNull();
  expect(screen.queryByTestId('ask-for-help-helpdesk-button')).toBeNull();
  fireEvent.click(desk); // the hub keeps nothing for later: with no desk there is nobody to send to
  expect(screen.getByTestId('vibe-assign-submit')).toBeDisabled();
  fireEvent.click(desk);
  fireEvent.click(screen.getByTestId('vibe-assign-submit'));

  await waitFor(() => expect(calls.navigate).toHaveBeenCalledOnce());
  expect(calls.send.mock.calls[0][0]).toMatchObject({
    diagnose: false,
    screen: { title: 'Agents', address: window.location.href, browser: navigator.userAgent },
  });
});
