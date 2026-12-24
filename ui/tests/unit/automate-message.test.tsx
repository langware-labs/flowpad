/**
 * "Automate messages like this": the Vibe icon's card starts a background session with the person's words, and the
 * message's chip says how it stands and opens it in Vibe — beside, never instead of, the worker started by hand.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AgenticProcess, FlowMessage, Trigger, TypeId, type Conversation } from '@sdk';

const { openDock, dock } = vi.hoisted(() => ({
  openDock: vi.fn(),
  dock: { options: {} as Record<string, string>, withOption: vi.fn((key: string, value: string | null) => ({ key, value })) },
}));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { openDock }, currentDock: dock }) }));
vi.mock('@src/components/conversation/apply-project-choice', () => ({ loadSavedProject: async () => null }));
vi.mock('@src/components/conversation/useProjectMapping', () => ({ loadProjectMapping: async () => ({}) }));

import { AutomateMessageButton, AutomateSessionChip } from '@src/components/conversation/AutomateMessage';
import { startAutomateSession } from '@src/components/conversation/useConversationSession';
import { automateMessageIds, automateState, sessionMessageIds } from '@src/hooks/conversation/useMessageAutomationSessions';

const MSG = '550e8400-e29b-41d4-a716-446655440002';
const CONV = '550e8400-e29b-41d4-a716-446655440003';
const PROC = '550e8400-e29b-41d4-a716-446655440001';
const messageTid = new TypeId(FlowMessage.type, MSG);

const session = (status: string, made = false, worker: string | null = 'complete') =>
  ({
    id: PROC,
    status,
    worker_status: worker,
    sharedContextEntities: [messageTid, ...(made ? [new TypeId(Trigger.type, CONV)] : [])],
    getContextEntryData: (tid: TypeId) => (tid.type === FlowMessage.type ? { role: 'automate' } : undefined),
  }) as unknown as AgenticProcess;

beforeEach(() => {
  dock.options = {};
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('the card', () => {
  const card = (onAutomate: (request: string) => Promise<unknown>) => {
    dock.options = { message_tags: `${MSG}:automate` };
    render(<AutomateMessageButton messageId={MSG} onAutomate={onAutomate} />);
    fireEvent.change(screen.getByTestId('message-automate-request'), { target: { value: ' draft the review ' } });
    fireEvent.click(screen.getByTestId('message-automate-submit'));
  };

  it('opens through the URL', () => {
    render(<AutomateMessageButton messageId={MSG} onAutomate={vi.fn()} />);
    expect(screen.queryByTestId('message-automate-card')).toBeNull();
    fireEvent.click(screen.getByTestId('message-automate-button'));
    expect(dock.withOption).toHaveBeenCalledWith('message_tags', `${MSG}:automate`);
  });

  it('hands over the words and closes', async () => {
    const onAutomate = vi.fn(async () => undefined);
    card(onAutomate);
    expect(onAutomate).toHaveBeenCalledWith('draft the review');
    await waitFor(() => expect(dock.withOption).toHaveBeenCalledWith('message_tags', null));
  });

  it('stays open with the words when the session could not start', async () => {
    card(() => Promise.reject(new Error('no worker')));
    expect((await within(screen.getByTestId('message-automate-card')).findByRole('alert')).textContent).toContain('no worker');
    expect((screen.getByTestId('message-automate-request') as HTMLTextAreaElement).value).toBe(' draft the review ');
    expect(dock.withOption).not.toHaveBeenCalled();
  });
});

it('starts in the background, keyed to the conversation and marked on the message', async () => {
  const launch = vi.spyOn(AgenticProcess, 'launch').mockResolvedValue({} as AgenticProcess);
  await startAutomateSession({
    conversation: { id: CONV, title: 'Hub PR' } as unknown as Conversation,
    messageId: MSG,
    worker: 'claude_code',
    request: 'draft the review',
  });
  const opts = launch.mock.calls[0][0];
  expect(opts).toMatchObject({ background: true, scratch: true, enableAssistant: true, target: `conversation-${CONV}` });
  expect(opts.launchPrompt).toContain('Use the auto-stream-inbox skill');
  expect(opts.launchPrompt).toContain(MSG);
  expect(opts.launchPrompt).toContain('draft the review');
  // Marked at creation: a share after the launch is overwritten by the starting worker's own save.
  expect(opts.sharedContextEntities).toEqual([`flow_message-${MSG}`]);
  expect(opts.sharedContextEntityData).toEqual({ [`flow_message-${MSG}`]: { role: 'automate' } });
});

describe('the session on the message', () => {
  it('is not the worker started by hand, which stays on offer', () => {
    expect(automateMessageIds(session('working'))).toEqual([MSG]);
    expect(sessionMessageIds(session('working'))).toEqual([]);
  });

  it('is ready only once it made an automation', () => {
    expect(automateState(session('starting'))).toBe('working');
    expect(automateState(session('working', true))).toBe('working');
    expect(automateState(session('ready.done', true))).toBe('ready');
    expect(automateState(session('ready.done'))).toBe('needs_you');
    expect(automateState(session('waiting.question'))).toBe('needs_you');
    expect(automateState(session('error.crashed'))).toBe('failed');
  });

  it('is at work from the moment it exists, before its first turn begins', () => {
    expect(automateState(session('ready', false, null))).toBe('working');
    expect(automateState(session('ready', false, 'initializing'))).toBe('working');
    // Read by the person, it is plain `ready` again: its turn ran, and it still made nothing.
    expect(automateState(session('ready'))).toBe('needs_you');
  });

  it('opens in Vibe', () => {
    render(<AutomateSessionChip session={session('working')} />);
    fireEvent.click(screen.getByTestId('message-automate-chip'));
    expect(openDock.mock.calls[0][0]).toMatchObject({ viewMode: 'vibe' });
  });
});
