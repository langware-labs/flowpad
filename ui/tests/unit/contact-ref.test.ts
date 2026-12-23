/**
 * ``ContactRef`` — the one shape every surface shows a contact in, and the only converters to it.
 *
 * Locked here: each hub roster ``type`` becomes its own kind (an agent's Identity is an agent that names
 * what it acts for), a picked team or deployment round-trips, and the one identity key tells kinds apart.
 */
import { describe, expect, it } from 'vitest';
import {
  contactFromMember,
  contactFromParticipant,
  contactKey,
  contactToParticipant,
  deploymentParticipant,
  isGroupPrincipal,
  memberPrincipalOf,
  teamAsParticipant,
} from '@sdk';

const ID = '550e8400-e29b-41d4-a716-446655440001';
const ROLES = ['member'];

describe('contactFromMember — one kind per roster type', () => {
  it.each([
    [{ type: 'user', id: ID, user_id: ID, email: 'a@x.io', name: 'A', roles: ROLES }, { kind: 'person', user_id: ID, email: 'a@x.io', name: 'A' }],
    [{ user_id: ID, email: 'a@x.io', name: 'A' }, { kind: 'person', user_id: ID, email: 'a@x.io', name: 'A' }],
    [{ type: 'team', id: ID, user_id: null, name: 'Initech', roles: ROLES }, { kind: 'team', id: ID, name: 'Initech' }],
    [{ type: 'organization', id: ID, user_id: null, name: 'Org', roles: ROLES }, { kind: 'organization', id: ID, name: 'Org' }],
    [
      { type: 'identity', id: ID, user_id: null, name: 'QA Cycle Manager', subject_typeid: 'deployment-7', roles: ROLES },
      { kind: 'agent', id: ID, name: 'QA Cycle Manager', subject: 'deployment-7' },
    ],
    [{ type: 'agent', id: ID, user_id: null, name: 'Old', roles: ROLES }, { kind: 'agent', id: ID, name: 'Old', subject: `agent-${ID}` }],
  ])('%j', (row, contact) => {
    expect(contactFromMember(row)).toEqual(contact);
  });

  it('answers the principal id the members endpoints take, and which rows are groups', () => {
    expect(memberPrincipalOf(contactFromMember({ type: 'identity', id: ID, user_id: null }))).toBe(ID);
    expect(memberPrincipalOf(contactFromMember({ user_id: 'hub-1' }))).toBe('hub-1');
    expect(isGroupPrincipal(contactFromMember({ type: 'team', id: ID }))).toBe(true);
    expect(isGroupPrincipal(contactFromMember({ type: 'identity', id: ID }))).toBe(false);
  });
});

describe('picked participants round-trip', () => {
  it('a team is one chip', () => {
    const p = teamAsParticipant({ id: ID, name: 'Initech' }, ROLES);
    expect(contactFromParticipant(p)).toEqual({ kind: 'team', id: ID, name: 'Initech' });
    expect(contactToParticipant(contactFromParticipant(p), ROLES)).toEqual(p);
  });

  it('a deployment is an agent that acts for it', () => {
    const p = deploymentParticipant(ID, 'Helper');
    expect(contactFromParticipant(p)).toEqual({ kind: 'agent', subject: `deployment-${ID}`, name: 'Helper' });
    expect(contactToParticipant(contactFromParticipant(p))).toEqual(p);
  });

  it('a person known only on a channel keeps their profile', () => {
    const c = contactFromParticipant({ name: 'Dana', channel: 'whatsapp', address: '+972500000000' });
    expect(c).toMatchObject({ kind: 'person', channel: 'whatsapp', address: '+972500000000' });
    expect(contactKey(c)).toBe('whatsapp:+972500000000');
  });
});

describe('contactKey', () => {
  it('never confuses a person with a team of the same name', () => {
    expect(contactKey({ kind: 'person', name: 'initech' })).not.toBe(contactKey({ kind: 'team', id: ID, name: 'initech' }));
  });
});
