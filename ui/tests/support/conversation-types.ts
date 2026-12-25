/**
 * One conversation of each special type, with the parts its screen draws: what the sanity tests open
 * (`conversation-types-sanity`) and what the shipped apps are run over (`shipped-conversation-apps`).
 */
import { readValue } from '@sdk/viewers/kinds';
import { ME, message, uuid, type Row } from './conversation-screen';

export interface ConversationType {
  /** The app's folder. */
  app: string;
  conversation: Row;
  messages: () => Row[];
  /** What Flowpad answers this app's reads. */
  answers?: Record<string, unknown>;
}

const file = (name: string) => ({ attachment_type: 'file', data: `data/${name}`, local_path: `/tmp/${name}` });

/** A channel as the backend sends it with the conversation. */
const channel = (name: string, over: Record<string, unknown>) => ({
  name, title: name, chip: true, home: false, transport: 'source', accepts_attachments: false, needs_cloud_login: false,
  hosts_sessions: false, actions: [], ...over,
});

export const AUTOMATION_CARD = {
  spec_kind: 'automation.result',
  status: 'done',
  summary: 'You used 1.2M tokens',
  details: [{ label: 'Sessions', value: '14 today' }],
};
export const AUTOMATIONS: ConversationType = {
  app: 'conversation-automations',
  conversation: {
    id: uuid(1), title: 'Daily usage', channel: 'automations', channel_source_id: `trigger-${uuid(91)}`,
    channel_spec: channel('automations', { home: true, transport: 'flowpad', app: 'conversation-automations' }),
  },
  messages: () => [
    message(uuid(101), 'You used 1.2M tokens', {
      kind: 'automation_result',
      sender_name: 'Daily usage',
      attachment: [file('card.value.json'), { attachment_type: 'type_id', data: `spec-${uuid(92)}` }],
    }),
  ],
  answers: { 'message.value': readValue(AUTOMATION_CARD), 'automation.state': { asked: [] } },
};

export const PR_ACTIONS = [
  { id: 'approve', label: 'Approve', done_mark: 'approved' },
  { id: 'request_changes', label: 'Request changes', needs_text: true, done_mark: 'changes_requested' },
  { id: 'merge', label: 'Merge', confirm: 'Merge this pull request into its base?', destructive: true },
];
export const PULL_REQUEST: ConversationType = {
  app: 'conversation-actions',
  conversation: {
    id: uuid(2),
    title: 'Fix the login',
    channel: 'code_review',
    channel_spec: channel('code_review', { title: 'Pull requests', app: 'conversation-actions', actions: PR_ACTIONS }),
  },
  messages: () => [
    message(uuid(201), 'Please review'),
    message(uuid(202), 'Needs a test', { mark: { key: 'changes_requested', label: 'Changes requested', tone: 'negative' } }),
  ],
};

const issue = (over: Record<string, unknown> = {}) => ({
  issue: {
    issue_typeid: `issue-${uuid(94)}`, kind: 'budget_exhausted', severity: 'error', status: 'open', count: 3,
    title: 'Token limit reached', detail: 'The agent has no tokens left.', machine: 'visitor 8f99', cause: 'HTTP 402',
    fix: { label: 'Refill', pointer: '/dock/hub/home' }, subject_typeid: '', ...over,
  },
});
export const MONITORING: ConversationType = {
  app: 'conversation-monitoring',
  conversation: { id: uuid(4), kind: 'monitoring', title: 'Monitoring' },
  messages: () => [
    message(uuid(401), 'Token limit reached', { metadata: issue() }),
    message(uuid(402), 'Resolved: Token limit reached', { metadata: issue({ follow_up: true }) }),
  ],
};

export const DIAGNOSIS_STATE = {
  state: 'open', availability: 'ready', finding: '', issue: 'The app is slow', request: 'The app is slow', diagnosing: false,
  reportable: true, reported: false, desk: 'Flowpad support', pass_on: '', worker_process_id: uuid(95), worker_process_name: 'flow diagnose',
  diagnosis: {
    status: 'needs_action', cause: 'project', cause_asset: '', title: 'The index is stale', summary: 's', symptoms: 'Every page waits',
    rca: 'It was never rebuilt', fix: 'Rebuild the index.', local_fix: true, bug: null, findings: [{ id: 'f', severity: 'low', title: 'Low disk' }],
  },
};
export const HELD = { items: [{ name: 'server.log', content: 'boot ok' }], private: false };
export const DIAGNOSIS: ConversationType = {
  app: 'conversation-diagnosis',
  conversation: { id: uuid(5), title: 'The app is slow', channel: 'diagnosis', initiated_by: ME },
  messages: () => [
    message(uuid(501), 'The app is slow', { kind: 'help_request', sender_id: ME }),
    message(uuid(502), 'First finding', { kind: 'diagnosis', sender_id: ME }),
    message(uuid(503), 'Second finding', { kind: 'diagnosis', sender_id: ME }),
  ],
  answers: { 'help.state': DIAGNOSIS_STATE, 'help.held': HELD },
};

export const IT_AGENT = uuid(96);
export const machine = (n: number) => `compute_node-${uuid(970 + n)}`;
const reply = (n: number, state: string, text: string, over: Record<string, unknown> = {}) =>
  message(uuid(610 + n), text, {
    sender_id: IT_AGENT,
    sender_name: 'IT agent',
    metadata: { it: { node_typeid: machine(n), code_last4: `000${n}`, state, send_id: 's1', op_id: 'disk', ...over } },
  });
export const IT: ConversationType = {
  app: 'conversation-it',
  conversation: { id: uuid(6), kind: 'it', title: 'Disk space', initiated_by: ME },
  messages: () => [
    message(uuid(601), 'How much disk is free?', {
      sender_id: ME,
      metadata: { it: { agent_id: IT_AGENT, op_id: 'disk', send_id: 's1' } },
    }),
    reply(1, 'done', '40 GB free', { value: { free_gb: 40 } }),
    reply(2, 'off', 'IT is off'),
  ],
};

export const CONVERSATION_TYPES = { AUTOMATIONS, PULL_REQUEST, MONITORING, DIAGNOSIS, IT };
