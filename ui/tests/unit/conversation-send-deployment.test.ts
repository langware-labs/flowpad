/**
 * "New conversation" with a deployment or a team picked. A team joins the same way, as ONE principal
 * with what a person gets (reader + runner), never expanded into its people.
 *
 * With a deployment picked: the deployment is added through the same
 * `members` call a person is invited with, as a `principal` -- never as an email or a user id -- with
 * reader + runner on the conversation. A deployment alone is enough to make the conversation a hub one.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { dataManager, teamAsParticipant } from '@sdk';
import { Conversation, deploymentParticipant } from '@sdk/entities/conversation';
import {
  createConversationForShare,
  hasRemoteParticipant,
  ownDeploymentConversation,
} from '@sdk/entities/conversation-send';

afterEach(() => vi.restoreAllMocks());

const D1 = '550e8400-e29b-41d4-a716-446655440001';
const DEPLOYMENT = deploymentParticipant(D1, 'helper · cloud');

interface MembersCall {
  principal?: string;
  recipient_email?: string;
  invitation_targets: { typeid: string; roles: string[] }[];
}

function backend() {
  const calls: { name: string; body: MembersCall }[] = [];
  // eslint-disable-next-line @typescript-eslint/require-await -- the mock stands in for an async save
  vi.spyOn(dataManager, 'save').mockImplementation(async (_typeId, _scope, json) => json as never);
  // eslint-disable-next-line @typescript-eslint/require-await -- the mock stands in for an async action
  vi.spyOn(dataManager, 'callAction').mockImplementation(async (info) => {
    calls.push({ name: info.name, body: info.bodyParameters as MembersCall });
    return [];
  });
  return calls;
}

describe('createConversationForShare with a deployment', () => {
  it('a deployment alone makes it a hub conversation', () => {
    expect(hasRemoteParticipant([DEPLOYMENT])).toBe(true);
  });

  it('adds the deployment as a principal with reader + runner', async () => {
    const calls = backend();

    const { conversation_id } = await createConversationForShare({ members: [DEPLOYMENT], title: 't' } as never);

    expect(calls.map((c) => c.name)).toEqual(['members']);
    expect(calls[0].body).toEqual({
      principal: `deployment-${D1}`,
      invitation_targets: [{ typeid: `conversation-${conversation_id}`, roles: ['reader', 'runner'] }],
    });
  });

  it('invites the people too, and never addresses the deployment as a person', async () => {
    const calls = backend();

    await createConversationForShare({ members: [DEPLOYMENT, { email: 'dana@example.com' }], title: 't' } as never);

    expect(calls.map((c) => c.body.recipient_email ?? c.body.principal)).toEqual([
      'dana@example.com',
      `deployment-${D1}`,
    ]);
  });
});

describe('createConversationForShare with a team', () => {
  const TEAM = teamAsParticipant({ id: D1, name: 'Initech' });

  it('a team alone makes it a hub conversation', () => {
    expect(hasRemoteParticipant([TEAM])).toBe(true);
  });

  it('adds the team as one principal with reader + runner', async () => {
    const calls = backend();

    const { conversation_id } = await createConversationForShare({ members: [TEAM], title: 't' } as never);

    expect(calls.map((c) => c.body)).toEqual([
      {
        principal: `team-${D1}`,
        invitation_targets: [{ typeid: `conversation-${conversation_id}`, roles: ['reader', 'runner'] }],
      },
    ]);
  });
});

describe('ownDeploymentConversation', () => {
  const ME = { type: 'user', user_id: 'u1' };
  const AGENT = { type: 'identity', subject_typeid: `deployment-${D1}` };

  /** The caller's conversations named after the deployment, each with who is in it. */
  const having = (...rosters: object[][]) =>
    vi
      .spyOn(Conversation, 'query')
      .mockResolvedValue(
        rosters.map((members, i) => ({ id: `c${i}`, fetchMembers: () => Promise.resolve(members) })) as never,
      );

  it('returns to the conversation the person already has with the agent', async () => {
    const calls = backend();
    having([ME, { type: 'user', user_id: 'u2' }], [ME, AGENT]);

    expect(await ownDeploymentConversation(D1, 'helper')).toBe('c1');
    expect(calls).toEqual([]);
  });

  it('starts one when the agent is only in a group with others', async () => {
    const calls = backend();
    having([ME, AGENT, { type: 'user', user_id: 'u2' }]);

    const id = await ownDeploymentConversation(D1, 'helper');

    expect(id).not.toBe('c0');
    expect(calls.map((c) => c.body.principal)).toEqual([`deployment-${D1}`]);
  });
});
