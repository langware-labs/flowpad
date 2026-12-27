/**
 * IT messages on the desktop: the IT conversation's chip, a machine's reply off the wire, and the
 * `agent/<id>/it_message` body a draft becomes. What the replies look like is the IT app's. Pure logic -- no backend.
 */
import { describe, expect, it } from 'vitest';
import { Conversation, ConversationKind } from '@sdk';
import type { ItReplyMeta } from '@sdk/entities/agent';
import { FlowMessage, issueReplyOf, itReplyOf, itRequestOf } from '@sdk/entities/flow-message';
import { chipsFor, conversationFacets, type CategoryInputs } from '@src/components/conversation/conversation-category';
import { itMessageRequest, opIdOf } from '@src/components/assets/editor/agent-profile/it-message';
import { itOperationOf } from '@src/components/conversation/it-sends';

function inputs(kind: ConversationKind): CategoryInputs {
  return {
    conv: { kind, archived_at: null } as unknown as Conversation,
    firstMessage: null,
    latestMessage: null,
    latestPtrTs: null,
    invitation: null,
    viewer: { email: 'teacher@x.test', cloudUserId: null },
  };
}

const reply = (over: Partial<ItReplyMeta>): ItReplyMeta => ({
  node_typeid: 'compute_node-1',
  code_last4: 'H8LC',
  state: 'done',
  ...over,
});

describe('IT conversation chip', () => {
  it('an IT conversation carries the IT chip', () => {
    const f = conversationFacets(inputs(ConversationKind.IT));
    expect(f.kind).toBe('it');
    expect(chipsFor(f).map((c) => c.key)).toEqual(['it']);
    expect(chipsFor(f)[0].label).toBe('IT');
  });

  it('a direct conversation has none', () => {
    expect(chipsFor(conversationFacets(inputs(ConversationKind.DIRECT)))).toEqual([]);
  });
});

describe('a machine reply', () => {
  it('reads off the hub metadata or the local it_reply', () => {
    const it = reply({ state: 'off' });
    expect(itReplyOf({ it })).toEqual(it);
    expect(itReplyOf(null)).toBeNull();
    // The owner's IT message carries metadata.it (its attachment names) but names no machine: not a reply.
    expect(itReplyOf({ it: { attachments: ['shape.json'] } })).toBeNull();
    expect(new FlowMessage({ metadata: { it } }).it_reply).toEqual(it);
    expect(new FlowMessage({ it_reply: it }).it_reply).toEqual(it);
  });
});

it('a Monitoring message names its issue, or is about none', () => {
  const issue = { issue_typeid: 'issue-1', title: 'x', status: 'bogus' };
  expect(issueReplyOf({ issue })?.status).toBe('open');
  expect(issueReplyOf({ issue: { title: 'x' } })).toBeNull();
  expect(issueReplyOf(null)).toBeNull();
});

describe('the it_message body', () => {
  const enc = (s: string) => new TextEncoder().encode(s);

  it('files ride as attachments; a *.shape.json becomes the answer shape', () => {
    const body = itMessageRequest('Check progress', [
      { name: 'class-status.md', bytes: enc('# skill') },
      { name: 'class-status.shape.json', bytes: enc('{"type":"object"}') },
    ]);
    expect(body).toEqual({
      text: 'Check progress',
      attachments: [{ name: 'class-status.md', content_b64: btoa('# skill') }],
      answer_shape: { type: 'object' },
      targets: 'all',
    });
  });

  it('a shape that is not an object is refused', () => {
    expect(() => itMessageRequest('x', [{ name: 'a.shape.json', bytes: enc('[1]') }])).toThrow(/JSON object/);
  });
});

const AGENT = 'agent-1';
const ID: Record<string, string> = {
  r1: '00000000-0000-4000-8000-000000000001',
  r2: '00000000-0000-4000-8000-000000000002',
  a1: '00000000-0000-4000-8000-000000000003',
  a2: '00000000-0000-4000-8000-000000000004',
  b1: '00000000-0000-4000-8000-000000000006',
  a1b: '00000000-0000-4000-8000-000000000007',
  old: '00000000-0000-4000-8000-000000000008',
  f1: '00000000-0000-4000-8000-000000000010',
};
const request = (id: string, sendId: string, at: string) =>
  new FlowMessage({
    id: ID[id],
    sender_id: 'owner-1',
    created_date: at,
    metadata: { it: { attachments: [], agent_id: AGENT, op_id: 'class-status', send_id: sendId } },
  } as never);
const answer = (id: string, node: string, sendId: string | undefined, at: string, over: Partial<ItReplyMeta> = {}) =>
  new FlowMessage({
    id: ID[id],
    text: `answer ${id}`,
    sender_id: AGENT,
    created_date: at,
    metadata: { it: { ...reply({ node_typeid: node, ...over }), ...(sendId ? { send_id: sendId } : {}) } },
  } as never);

describe('an operation id', () => {
  it('is the name as the hub slugs it', () => {
    expect(opIdOf('Class status')).toBe('class-status');
    expect(opIdOf('  Hall of Fame: update #2 ')).toBe('hall-of-fame-update-2');
    expect(opIdOf('!!!')).toBe('');
    expect(opIdOf('x'.repeat(200))).toHaveLength(64);
  });

  it('the owner request names its send, a reply does not', () => {
    const it = { attachments: [], agent_id: AGENT, op_id: 'class-status', send_id: 's1' };
    expect(itRequestOf({ it })).toEqual({ agent_id: AGENT, op_id: 'class-status', send_id: 's1' });
    expect(itRequestOf({ it: { attachments: [] } })).toBeNull(); // a request from before operations
    expect(itRequestOf({ it: { node_typeid: 'compute_node-1', send_id: 's1' } })).toBeNull();
    expect(new FlowMessage({ metadata: { it } }).it_request?.send_id).toBe('s1');
  });
});

describe('who the composer sends to', () => {
  const at = (minute: string) => `2026-11-10T${minute}:00Z`;

  it('the newest request, and every machine that answered it once', () => {
    const fms = [
      request('r1', 's1', at('10:00')),
      answer('a1', 'compute_node-1', 's1', at('10:01'), { state: 'off' }),
      answer('a2', 'compute_node-2', 's1', at('10:02')),
      answer('a1b', 'compute_node-1', 's1', at('10:05')), // asked again: still one machine
    ];
    expect(itOperationOf(fms)).toEqual({ agentId: AGENT, machines: 2 });
    expect(itOperationOf([...fms, request('r2', 's2', at('11:00')), answer('b1', 'compute_node-1', 's2', at('11:01'))])).toEqual({
      agentId: AGENT,
      machines: 1,
    });
  });

  it('counts no message the agent did not write, and nothing without a request', () => {
    const forged = answer('f1', 'compute_node-1', 's1', at('10:02'));
    forged.sender_id = 'owner-1';
    expect(itOperationOf([request('r1', 's1', at('10:00')), forged])).toEqual({ agentId: AGENT, machines: 0 });
    expect(itOperationOf([answer('old', 'compute_node-1', undefined, at('10:00'))])).toBeNull();
  });
});
