/**
 * Which agents the New conversation form and the contacts book offer.
 *
 * Locked here:
 *  - An agent is offered as its deployments: the hub adds a deployment to a conversation, never an agent.
 *  - Only a deployment the caller holds a role on, and never an invite one.
 *  - A picked one is one participant keyed `deployment-<id>`, granted reader + runner.
 */
import { describe, expect, it } from 'vitest';
import { AgentMode } from '@sdk';
import { deploymentTypeIdOf, isAgentParticipant } from '@sdk/entities/conversation';
import {
  agentParticipant,
  filterAgents,
  invitableAgents,
  type HubAgentRow,
  type HubDeploymentRow,
} from '@src/components/contact-picker/use-agent-suggestions';
import { participantKey } from '@src/components/contact-picker/use-contacts';

const UUID = (n: number) => `550e8400-e29b-41d4-a716-4466554400${String(n).padStart(2, '0')}`;

const agent = (n: number): HubAgentRow => ({ id: UUID(n), name: `helper-${n}` });

function deployment(n: number, agentN: number, over: Partial<HubDeploymentRow> = {}): HubDeploymentRow {
  return {
    id: UUID(n),
    main_agent_id: `agent-${UUID(agentN)}`,
    environment: 'production',
    expand: { roles: ['owner'] },
    ...over,
  };
}

describe('invitableAgents', () => {
  it('offers a deployment under its agent’s name', () => {
    expect(invitableAgents([agent(1)], [deployment(11, 1)])).toEqual([{ id: UUID(11), name: 'helper-1' }]);
  });

  it('names the environment when the agent has several', () => {
    const rows = [deployment(11, 1), deployment(12, 1, { environment: 'staging' })];
    expect(invitableAgents([agent(1)], rows).map((a) => a.name)).toEqual([
      'helper-1 · production',
      'helper-1 · staging',
    ]);
  });

  it('never offers one without a role, without an agent, or an invite one', () => {
    const rows = [
      deployment(11, 1, { expand: { roles: [] } }),
      deployment(12, 1, { main_agent_id: null }),
      deployment(13, 1, { agent_mode: AgentMode.Public }),
      deployment(14, 1, { template_deployment_id: UUID(13) }),
    ];
    expect(invitableAgents([agent(1)], rows)).toEqual([]);
  });

  it('matches the name as the person types', () => {
    const all = invitableAgents([agent(1), agent(2)], [deployment(11, 1), deployment(12, 2)]);
    expect(filterAgents(all, 'HELPER-2')).toEqual([{ id: UUID(12), name: 'helper-2' }]);
  });
});

describe('agentParticipant', () => {
  it('is one participant keyed deployment-<id>, granted reader + runner', () => {
    const p = agentParticipant({ id: UUID(1), name: 'helper-1' });
    expect(p).toMatchObject({ kind: 'agent', typeid: `deployment-${UUID(1)}`, name: 'helper-1' });
    expect(p.roles).toEqual(['reader', 'runner']);
    expect(p.user_id ?? null).toBeNull();
    expect(p.email ?? null).toBeNull();
    expect(participantKey(p)).toBe(`deployment-${UUID(1)}`);
    expect(isAgentParticipant(p)).toBe(true);
    expect(deploymentTypeIdOf(p)?.toString()).toBe(`deployment-${UUID(1)}`);
  });

  it('does not collide with a person who has the agent’s name', () => {
    const person = { name: 'helper-1', email: null };
    expect(isAgentParticipant(person)).toBe(false);
    expect(participantKey(person)).not.toBe(participantKey(agentParticipant({ id: UUID(1), name: 'helper-1' })));
  });
});
