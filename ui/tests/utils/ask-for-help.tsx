/**
 * Shared drivers for api-tier tests of "Ask someone for help" and support tickets: a backend
 * logged in to a hub, and the real dialog driven the way a person does it.
 */
import { adjusted } from '../adjustableTimeout';
import { fireEvent, render, waitFor, within } from '@testing-library/react';
import { dataContext } from '@sdk';
import { cloudManager } from '@sdk/services/cloud_login';
import { MemoryRouter } from 'react-router';
import { expect, vi } from 'vitest';
import { AskForHelpDialog } from '@src/components/help/AskForHelpDialog';
import { apiTestSetup } from './test-utils';

/** `apiTestSetup`, plus the hub login the app's boot reads (main.ts → cloudManager) and the
 *  tier's setup does not. Fails fast when the backend is not logged in to a hub. */
export async function hubLoggedInSetup(signupInfo: unknown, testName: string): Promise<void> {
  await apiTestSetup(signupInfo, testName);
  await cloudManager.refreshStatus();
  expect(dataContext.cloudLoginAvailable, 'needs a hub-logged-in backend (FLOW_INSTANCE=…)').toBe(true);
}

/** `hubLoggedInSetup` for a file that runs wherever a hub is reachable: on a backend with no hub
 *  login (the CI tier's) the test is skipped, not failed. */
export async function hubLoggedInSetupOrSkip(
  signupInfo: unknown,
  ctx: { task: { name: string }; skip: (note?: string) => never },
): Promise<void> {
  await apiTestSetup(signupInfo, ctx.task.name);
  await cloudManager.refreshStatus();
  if (!dataContext.cloudLoginAvailable) ctx.skip('needs a hub-logged-in backend (FLOW_INSTANCE=…)');
}

/** A PNG-signed file of `size` bytes. */
export function png(name: string, size: number): File {
  const bytes = new Uint8Array(size);
  bytes.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  return new File([bytes], name, { type: 'image/png' });
}

export interface AskOutcome {
  taskId?: string;
  conversationId?: string;
  error?: string;
  ms: number;
}

/** One ask through the real dialog: what is wrong, files, the person, Send — until it is saved or shows its
 *  error row. Scoped to its own dialog, so several can run at once. */
export async function askForHelp(opts: {
  projectId: string | null;
  to: string;
  title: string;
  files?: File[];
}): Promise<AskOutcome> {
  const onAsked = vi.fn();
  const { container, unmount } = render(
    // The dialog hosts the help-desk loader, which navigates (useDockNavigation): it lives under a router.
    <MemoryRouter>
      <AskForHelpDialog open onOpenChange={() => {}} projectId={opts.projectId} origin="vibe" onAsked={onAsked} />
    </MemoryRouter>,
  );
  // Radix portals the dialog to body: the newest one is this render's.
  const dialogs = container.ownerDocument.querySelectorAll('[role="dialog"]');
  const dialog = dialogs[dialogs.length - 1] as HTMLElement;
  const q = within(dialog);
  // One screen: what is wrong, the files, the person.
  fireEvent.change(q.getByTestId('vibe-assign-notes'), { target: { value: opts.title } });
  const files = opts.files ?? [];
  if (files.length) {
    fireEvent.change(dialog.querySelector('input[type="file"]')!, { target: { files } });
    await waitFor(() => expect(q.getAllByText(files[files.length - 1].name).length).toBeGreaterThan(0));
  }
  const person = q.getByTestId('vibe-assign-person');
  fireEvent.change(person, { target: { value: opts.to } });
  fireEvent.blur(person);

  // Send is off until the dialog knows who can be asked (it reads the desks when it opens).
  await waitFor(() => expect(q.getByTestId('vibe-assign-submit')).not.toBeDisabled());
  const started = performance.now();
  fireEvent.click(q.getByTestId('vibe-assign-submit'));
  const errorRow = () => dialog.querySelector('p.border-destructive\\/60');
  // The tier's own test cap; an ask that takes longer is a finding.
  await waitFor(() => expect(onAsked.mock.calls.length > 0 || errorRow() !== null).toBe(true), {
    timeout: adjusted(15000),
  });
  const asked = onAsked.mock.calls[0]?.[0] as { task_id?: string; conversation_id?: string } | undefined;
  const outcome: AskOutcome = {
    taskId: asked?.task_id ?? undefined,
    conversationId: asked?.conversation_id,
    error: errorRow()?.textContent ?? undefined,
    ms: Math.round(performance.now() - started),
  };
  unmount();
  return outcome;
}
