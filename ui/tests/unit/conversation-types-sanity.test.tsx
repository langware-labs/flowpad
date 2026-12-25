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

import { isOffered, ME, message, offers, openConversation, OTHER, press, shows, timesShown, uuid } from '../support/conversation-screen';

afterEach(() => vi.restoreAllMocks());

const file = (name: string) => ({ attachment_type: 'file', data: `data/${name}`, local_path: `/tmp/${name}` });

it('Automations: the result, and "Ask about this" and the rule it came from', async () => {
  vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(
    JSON.stringify({ spec_kind: 'automation.result', status: 'done', summary: 'You used 1.2M tokens', details: [] }),
  );
  openConversation(
    { id: uuid(1), title: 'Daily usage', channel: 'automations', channel_source_id: `trigger-${uuid(91)}` },
    [
      message(uuid(101), 'You used 1.2M tokens', {
        kind: 'automation_result',
        sender_name: 'Daily usage',
        attachment: [file('card.value.json'), { attachment_type: 'type_id', data: `spec-${uuid(92)}` }],
      }),
    ],
  );
  await shows('You used 1.2M tokens');
  await offers('Ask about this', 'Daily usage');
});

it('Pull request: its actions; Merge asks first, Approve runs at once', async () => {
  const actions = [
    { id: 'approve', label: 'Approve', done_mark: 'approved' },
    { id: 'request_changes', label: 'Request changes', needs_text: true, done_mark: 'changes_requested' },
    { id: 'merge', label: 'Merge', confirm: 'Merge this pull request into its base?', destructive: true },
  ];
  const channel_spec = { name: 'code_review', title: 'Pull requests', chip: true, home: false, transport: 'source', accepts_attachments: false, needs_cloud_login: false, hosts_sessions: false, actions };
  const { asked } = openConversation({ id: uuid(2), title: 'Fix the login', channel: 'code_review', channel_spec }, [
    message(uuid(201), 'Please review'),
    message(uuid(202), 'Needs a test', { mark: { key: 'changes_requested', label: 'Changes requested', tone: 'negative' } }),
  ]);
  await shows('Please review', 'Changes requested');
  await offers('Approve', 'Request changes', 'Merge');
  await press('Merge');
  await shows('Merge this pull request into its base?');
  expect(asked('act')).toEqual([]);
});

it('Pull request: Approve reaches the channel', async () => {
  const channel_spec = { name: 'code_review', title: 'Pull requests', chip: true, home: false, transport: 'source', accepts_attachments: false, needs_cloud_login: false, hosts_sessions: false, actions: [{ id: 'approve', label: 'Approve', done_mark: 'approved' }] };
  const { asked } = openConversation({ id: uuid(3), title: 'Fix the login', channel: 'code_review', channel_spec }, [
    message(uuid(301), 'Please review'),
  ]);
  await press('Approve');
  await waitFor(() => expect(asked('act')).toEqual([expect.objectContaining({ action: 'approve' })]));
});

it('Monitoring: the issue with its status and moves, and no line of its own for "Resolved"', async () => {
  const issue = (over: Record<string, unknown> = {}) => ({
    issue: {
      issue_typeid: `issue-${uuid(94)}`, kind: 'budget_exhausted', severity: 'error', status: 'open', count: 3,
      title: 'Token limit reached', detail: 'The agent has no tokens left.', machine: 'visitor 8f99',
      fix: { label: 'Refill', pointer: '/dock/hub/home' }, subject_typeid: '', ...over,
    },
  });
  const { asked } = openConversation({ id: uuid(4), kind: 'monitoring', title: 'Monitoring' }, [
    message(uuid(401), 'Token limit reached', { metadata: issue() }),
    message(uuid(402), 'Resolved: Token limit reached', { metadata: issue({ follow_up: true }) }),
  ]);
  await shows('Token limit reached', 'The agent has no tokens left.', 'visitor 8f99', '×3', 'Open');
  await offers('Refill', 'Mark in progress', 'Close');
  expect(timesShown('Resolved: Token limit reached')).toBe(0);
  await press('Close');
  await waitFor(() => expect(asked('status')).toEqual([{ status: 'closed' }]));
});

it('Diagnosis: the request and its diagnosis once, with Fix, Ask for help and Done', async () => {
  const diagnosis = {
    state: 'open', availability: 'ready', finding: '', issue: 'The app is slow', request: 'The app is slow', diagnosing: false,
    reportable: true, reported: false, desk: 'Flowpad support', pass_on: '', worker_process_id: uuid(95), worker_process_name: 'flow diagnose',
    diagnosis: { status: 'needs_action', cause: 'project', cause_asset: '', title: 'The index is stale', summary: 's', rca: 'r', fix: 'Rebuild the index.', local_fix: true, bug: null, findings: [] },
  };
  const { asked } = openConversation(
    { id: uuid(5), title: 'The app is slow', channel: 'diagnosis', initiated_by: ME },
    [
      message(uuid(501), 'The app is slow', { kind: 'help_request', sender_id: ME }),
      message(uuid(502), 'First finding', { kind: 'diagnosis', sender_id: ME }),
      message(uuid(503), 'Second finding', { kind: 'diagnosis', sender_id: ME }),
    ],
    { respond: (req) => (req.path.endsWith('/help-request-diagnosis') ? diagnosis : undefined) },
  );
  await shows('The app is slow', 'The index is stale', 'Rebuild the index.', 'Open');
  await offers('Fix', 'Ask for help', 'Done');
  expect(timesShown('First finding') + timesShown('Second finding')).toBe(0);
  await press('Fix');
  await waitFor(() => expect(asked('help-request-fix')).toHaveLength(1));
});

it('IT: every machine answer is one row, and a disabled machine offers to run it', async () => {
  const agent = uuid(96);
  const reply = (n: number, state: string, text: string) =>
    message(uuid(610 + n), text, {
      sender_id: agent,
      sender_name: 'IT agent',
      metadata: { it: { node_typeid: `compute_node-${uuid(970 + n)}`, code_last4: `000${n}`, state, send_id: 's1', op_id: 'disk' } },
    });
  const { asked } = openConversation({ id: uuid(6), kind: 'it', title: 'Disk space', initiated_by: ME }, [
    message(uuid(601), 'How much disk is free?', { sender_id: ME, metadata: { it: { agent_id: agent, op_id: 'disk', send_id: 's1' } } }),
    reply(1, 'done', '40 GB free'),
    reply(2, 'off', 'IT is off'),
  ]);
  await shows('How much disk is free?', '••••0001', '40 GB free', '••••0002', 'IT is disabled on this machine');
  expect(timesShown('40 GB free')).toBe(1);
  await offers('Enable and run');
  await press('Enable and run');
  // That one machine is enabled, and asked its own send again; the composer still writes to all of them.
  const machine = `compute_node-${uuid(972)}`;
  await waitFor(() => expect(asked('it_message')).toEqual([{ rerun: true, conversation_id: uuid(6), targets: [machine], send_id: 's1' }]));
  expect(asked('it_sessions')).toEqual([{ targets: [machine], on: true }]);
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
