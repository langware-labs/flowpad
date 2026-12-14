/**
 * Which deployments the New conversation form, the contacts book and a conversation's members list offer.
 *
 * Locked here:
 *  - A deployment is offered when the caller may `use` it -- what the hub asks when it is added -- it runs an
 *    agent, and its machine signs in as an Identity. Public templates, visitors' machines and a deployment on a
 *    person's own computer are never offered.
 *  - A row read without its permissions is never offered.
 *  - It is named by its agent, then itself.
 *  - A picked deployment is one participant keyed `deployment-<id>`, granted reader + runner.
 */
import { describe, expect, it } from 'vitest';
import { deploymentTypeIdOf, isDeploymentParticipant } from '@sdk/entities/conversation';
import {
  deploymentParticipant,
  filterDeployments,
  invitableDeployments,
  type HubDeploymentRow,
} from '@src/components/contact-picker/use-deployment-suggestions';
import { participantKey } from '@src/components/contact-picker/use-contacts';

const UUID = (n: number) => `550e8400-e29b-41d4-a716-4466554400${String(n).padStart(2, '0')}`;
const AGENT = { id: UUID(90), name: 'helper' };

function deployment(n: number, over: Partial<HubDeploymentRow> = {}): HubDeploymentRow {
  return {
    id: UUID(n),
    name: `cloud-${n}`,
    main_agent_id: `agent-${AGENT.id}`,
    agent_mode: 'shared',
    identity: 'deployment',
    target: { provider: 'e2b' },
    expand: { roles: ['runner'], allowed_actions: ['read', 'use'] },
    ...over,
  };
}

describe('invitableDeployments', () => {
  it('offers a deployment the caller may use, named by its agent', () => {
    expect(invitableDeployments([deployment(1)], [AGENT])).toEqual([{ id: UUID(1), name: 'helper · cloud-1' }]);
  });

  it('offers one to its owner, whose actions the hub spells out by type', () => {
    const owned = deployment(1, { expand: { roles: ['owner'], allowed_actions: ['agent.use', 'deployment.use'] } });
    expect(invitableDeployments([owned], [AGENT])).toHaveLength(1);
  });

  it('offers a private deployment: the hub places the person their own machine', () => {
    expect(invitableDeployments([deployment(1, { agent_mode: 'private' })], [AGENT])).toHaveLength(1);
  });

  it('never offers one the caller may only read, or read without its permissions', () => {
    const readOnly = deployment(1, { expand: { roles: ['reader'], allowed_actions: ['read'] } });
    expect(invitableDeployments([readOnly, deployment(2, { expand: null })], [AGENT])).toEqual([]);
  });

  it('never offers one that cannot answer', () => {
    const rows = [
      deployment(1, { main_agent_id: null }),
      deployment(2, { identity: 'user' }),
      deployment(3, { agent_mode: 'public' }),
      deployment(4, { template_deployment_id: UUID(9) }),
      deployment(5, { target: { provider: 'local' } }),
    ];
    expect(invitableDeployments(rows, [AGENT])).toEqual([]);
  });

  it('names one whose agent is not listed by itself', () => {
    expect(invitableDeployments([deployment(1)], [])).toEqual([{ id: UUID(1), name: 'cloud-1' }]);
  });

  it('matches the name as the person types', () => {
    const offered = invitableDeployments([deployment(1), deployment(2)], [AGENT]);
    expect(filterDeployments(offered, 'CLOUD-2')).toEqual([{ id: UUID(2), name: 'helper · cloud-2' }]);
  });
});

describe('deploymentParticipant', () => {
  it('is one participant keyed deployment-<id>, granted reader + runner', () => {
    const p = deploymentParticipant({ id: UUID(1), name: 'helper · cloud-1' });
    expect(p).toMatchObject({ kind: 'deployment', typeid: `deployment-${UUID(1)}`, name: 'helper · cloud-1' });
    expect(p.roles).toEqual(['reader', 'runner']);
    expect(p.user_id ?? null).toBeNull();
    expect(p.email ?? null).toBeNull();
    expect(participantKey(p)).toBe(`deployment-${UUID(1)}`);
    expect(isDeploymentParticipant(p)).toBe(true);
    expect(deploymentTypeIdOf(p)?.toString()).toBe(`deployment-${UUID(1)}`);
  });

  it('does not collide with a person who has the deployment’s name', () => {
    const person = { name: 'helper · cloud-1', email: null };
    expect(isDeploymentParticipant(person)).toBe(false);
    expect(participantKey(person)).not.toBe(
      participantKey(deploymentParticipant({ id: UUID(1), name: 'helper · cloud-1' })),
    );
  });
});
