/**
 * What each special conversation shows on the real screen: one test per type, over the same `ConversationPanel`
 * a person opens. They say what the person can read and press, never which component draws it, so a type can
 * change how it is built and these must still pass.
 */
import { screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { FSRef, remoteAccess } from '@sdk';

const who = vi.hoisted(() => ({ id: '11111111-1111-4111-8111-111111111111' }));
vi.mock('@sdk/react/hooks', async (orig) => {
  const real = await orig<typeof import('@sdk/react/hooks')>();
  return { ...real, useAuth: () => ({ ...real.useAuth(), cloudUser: { id: who.id, name: 'Me' } }) };
});

import { isOffered, ME, message, offers, openConversation, OTHER, press, shows, timesShown, uuid, withItsApp } from '../support/conversation-screen';
import { AUTOMATION_CARD, AUTOMATIONS, CONVERSATION_TYPES, DAILY_USAGE, DIAGNOSIS, DIAGNOSIS_STATE, IT, machine, MONITORING, PULL_REQUEST } from '../support/conversation-types';
import type { Responder } from '../utils/dock-loader-harness';

afterEach(() => vi.restoreAllMocks());

/** A conversation of one of these types, with its app running. */
async function open(type: (typeof CONVERSATION_TYPES)[keyof typeof CONVERSATION_TYPES], respond?: Responder) {
  const opened = openConversation(type.conversation, type.messages(), { respond });
  await withItsApp();
  return opened;
}

it('Automations: which one it is, the result and why, and "Ask about this"', async () => {
  vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(JSON.stringify(AUTOMATION_CARD));
  await open(AUTOMATIONS);
  await shows('You used 1.2M tokens', 'Sessions', '14 today', DAILY_USAGE.why);
  await shows('Automations:Report usage:Daily usage');
  await offers('Ask about this');
});

it('Automations: an answer with no card says why too, and opens the automation beside the message', async () => {
  const answer = message(uuid(103), 'Two pull requests wait for you', { kind: 'automation_result', automation: DAILY_USAGE });
  openConversation({ ...AUTOMATIONS.conversation, id: uuid(9) }, [answer]);
  await shows('Two pull requests wait for you', DAILY_USAGE.why);
  await press('Open the automation');
  await waitFor(() => expect(screen.getByTestId('conversation-automation').textContent).toContain('Daily usage'));
  expect(screen.getByText('Two pull requests wait for you'), 'the message stays on the screen').toBeTruthy();
});

it('Pull request: its actions; Merge asks first, Approve runs at once', async () => {
  const { asked } = await open(PULL_REQUEST);
  await shows('Please review', 'Changes requested');
  await offers('Approve', 'Request changes', 'Merge');
  await press('Merge');
  await shows('Merge this pull request into its base?');
  expect(asked('act')).toEqual([]);
});

it('Pull request: Approve reaches the channel', async () => {
  const { asked } = await open(PULL_REQUEST);
  await press('Approve');
  await waitFor(() => expect(asked('act')).toEqual([expect.objectContaining({ action: 'approve' })]));
});

it('Monitoring: the issue with its status and moves, and no line of its own for "Resolved"', async () => {
  const { asked } = await open(MONITORING);
  await shows('Token limit reached', 'The agent has no tokens left.', 'visitor 8f99', '×3', 'Open');
  await offers('Refill', 'Mark in progress', 'Close');
  expect(timesShown('Resolved: Token limit reached')).toBe(0);
  await press('Close');
  await waitFor(() => expect(asked('status')).toEqual([{ status: 'closed' }]));
  await offers('Reopen');
});

it('Diagnosis: the request and its diagnosis once, with Fix, Ask for help and Done', async () => {
  const { asked } = await open(DIAGNOSIS, (req) => (req.path.endsWith('/help-request-diagnosis') ? DIAGNOSIS_STATE : undefined));
  await shows('The app is slow', 'The index is stale', 'Rebuild the index.', 'Open');
  await offers('Fix', 'Ask for help', 'Done');
  expect(timesShown('First finding') + timesShown('Second finding')).toBe(0);
  await press('Fix');
  await waitFor(() => expect(asked('help-request-fix')).toHaveLength(1));
});

it('IT: every machine answer is one row, and a disabled machine offers to run it', async () => {
  const { asked } = await open(IT);
  await shows('How much disk is free?', '••••0001', '40 GB free', '••••0002', 'IT is disabled on this machine');
  await waitFor(() => expect(timesShown('40 GB free')).toBe(1));
  await press('Enable and run');
  // That one machine is enabled, and asked its own send again; the composer still writes to all of them.
  await waitFor(() => expect(asked('it_message')).toEqual([{ rerun: true, conversation_id: IT.conversation.id, targets: [machine(2)], send_id: 's1' }]));
  expect(asked('it_sessions')).toEqual([{ targets: [machine(2)], on: true }]);
  expect(screen.getByPlaceholderText('Send to 2 machines')).toBeTruthy();
});

it('Remote control: a locked machine takes no message', async () => {
  vi.spyOn(remoteAccess, 'status').mockResolvedValue({ device: 'approved', open: false, open_until: null, devices_count: 1, running: false, hours_options: [1] } as never);
  openConversation(
    { id: uuid(7), kind: 'remote_control', channel: 'remote_control', title: 'Remote control · mac' },
    [message(uuid(701), 'You are connected.', { sender_name: 'Flowpad Assistant', metadata: { rc: { kind: 'text' } } })],
    { query: `?node=${uuid(97)}` },
  );
  await shows('You are connected.');
  const input = await screen.findByPlaceholderText('Locked');
  expect((input as HTMLTextAreaElement).disabled || input.getAttribute('aria-disabled') === 'true').toBe(true);
});

it('Help desk: the customer reads the desk, never the name of who answered', async () => {
  openConversation(
    { id: uuid(8), kind: 'helpdesk', title: 'It crashed', initiated_by: ME, remote: true },
    [message(uuid(801), 'It crashed', { sender_id: ME }), message(uuid(802), 'Looking into it', { sender_id: OTHER, sender_name: 'Acme support' })],
    { respond: (req) => (/\/members$/.test(req.path) ? [{ user_id: ME, name: 'Me', roles: ['owner'] }, { user_id: OTHER, name: 'Dana Staff', roles: [] }] : undefined) },
  );
  await shows('It crashed', 'Looking into it', 'Acme support');
  expect(isOffered('Pick up')).toBe(false);
  expect(screen.queryAllByTestId(/^message-bubble-/).map((b) => b.textContent).join()).not.toContain('Dana Staff');
});

it('Help desk: the staff see the ticket and the team side together', async () => {
  const TEAM = uuid(98);
  openConversation(
    { id: uuid(9), kind: 'helpdesk', title: 'It crashed', initiated_by: OTHER, remote: true },
    [message(uuid(901), 'It crashed')],
    { respond: (req) => (req.path.endsWith('/team_conversation') ? { id: TEAM } : req.path.endsWith(`/conversation/${TEAM}`) ? { type: 'conversation', id: TEAM, kind: 'helpdesk_team' } : req.path.endsWith(`/conversation/${TEAM}/flow_message`) ? [message(uuid(902), 'Seen this before', { conversation_id: TEAM })] : undefined) },
  );
  await shows('It crashed', 'Seen this before');
  expect(screen.getByTestId('ticket-timeline')).toBeTruthy();
});
