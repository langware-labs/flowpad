import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@sdk')>()),
  createHelpDeskAgent: vi.fn(() => Promise.resolve({ agent_id: 'a1' })),
}));

import { createHelpDeskAgent, HelpDeskAgentSide } from '@sdk';
import { HelpDeskAgentDialog } from '@src/components/helpdesk/HelpDeskAgentDialog';

const DESK = 'd0d0d0d0-0000-4000-8000-000000000001';

function open(onSettled: () => void = () => {}, side = HelpDeskAgentSide.CUSTOMER) {
  render(
    <HelpDeskAgentDialog deskId={DESK} deskName="ACME" side={side} onOpenChange={() => {}} onSettled={onSettled} />,
  );
  return screen.getByTestId<HTMLTextAreaElement>('help-desk-agent-instructions');
}

const type = (box: HTMLTextAreaElement, value: string) => fireEvent.change(box, { target: { value } });

async function pickFile(box: HTMLTextAreaElement, content: string) {
  fireEvent.change(screen.getByTestId('help-desk-agent-file'), {
    target: { files: [new File([content], 'agent.md', { type: 'text/markdown' })] },
  });
  await waitFor(() => expect(box.value).toBe(content));
}

async function launchedWith(): Promise<string | undefined> {
  fireEvent.click(screen.getByTestId('help-desk-agent-next'));
  fireEvent.click(screen.getByTestId('help-desk-agent-launch'));
  await waitFor(() => expect(createHelpDeskAgent).toHaveBeenCalledTimes(1));
  return vi.mocked(createHelpDeskAgent).mock.calls[0][0].instructions;
}

describe('HelpDeskAgentDialog — instructions', () => {
  beforeEach(() => vi.mocked(createHelpDeskAgent).mockClear());
  afterEach(cleanup);

  it('an untouched box launches with nothing written, which means the default', async () => {
    expect(open().placeholder).toContain('Leave empty for the default: it thanks the customer');
    expect(await launchedWith()).toBe('');
  });

  it('typed text is what the agent is launched with, over an earlier file', async () => {
    const box = open();
    await pickFile(box, 'from the file');
    type(box, 'typed by hand');
    expect(await launchedWith()).toBe('typed by hand');
  });

  it('a picked file replaces the typed text, and is what the agent is launched with', async () => {
    const box = open();
    type(box, 'typed by hand');
    await pickFile(box, 'from the file');
    expect(await launchedWith()).toBe('from the file');
  });

  it('the support agent is held to its own limits: no auto mode switch', () => {
    open();
    fireEvent.click(screen.getByTestId('help-desk-agent-next'));
    expect(screen.getByTestId('help-desk-agent-limits')).toBeTruthy();
    expect(screen.queryByTestId('help-desk-agent-auto-mode')).toBeNull();
  });

  it('the auto mode switch decides the permissions the team agent is launched with', async () => {
    vi.mocked(createHelpDeskAgent).mockClear();
    open(undefined, HelpDeskAgentSide.TEAM);
    fireEvent.click(screen.getByTestId('help-desk-agent-next'));
    fireEvent.click(screen.getByTestId('help-desk-agent-auto-mode'));
    fireEvent.click(screen.getByTestId('help-desk-agent-launch'));
    await waitFor(() => expect(createHelpDeskAgent).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createHelpDeskAgent).mock.calls[0][0].permissions).toBe('auto');
  });
});

describe('HelpDeskAgentDialog — a failed launch', () => {
  afterEach(cleanup);

  it('reads the desk again, since the agent may already exist', async () => {
    vi.mocked(createHelpDeskAgent).mockClear().mockRejectedValueOnce(new Error('was made, but its deploy failed'));
    const onSettled = vi.fn();
    open(onSettled);
    fireEvent.click(screen.getByTestId('help-desk-agent-next'));
    fireEvent.click(screen.getByTestId('help-desk-agent-launch'));
    await waitFor(() => expect(onSettled).toHaveBeenCalledTimes(1));
  });
});
