/**
 * One join from "what a surface knows of a person" to the user's contact: a Flowpad member by hub id or
 * email, somebody on an outside channel by their address there. A bare name finds nobody.
 */
import { expect, it } from 'vitest';
import { User } from '@sdk';
import { findContact, hasIdentity } from '@src/components/contacts/person';

const noa = new User({ id: '11111111-1111-4111-8111-111111111111', user_id: 'hub-noa', email: 'Noa@Local.test' });
const dana = new User({
  id: '22222222-2222-4222-8222-222222222222',
  profiles: [{ channel: 'slack', address: 'U42' }],
});
const contacts = [noa, dana];

it('finds a Flowpad member by hub id, by local id, or by email in any case', () => {
  expect(findContact(contacts, { user_id: 'hub-noa' })).toBe(noa);
  expect(findContact(contacts, { user_id: '11111111-1111-4111-8111-111111111111' })).toBe(noa);
  expect(findContact(contacts, { email: 'noa@local.test' })).toBe(noa);
});

it('finds somebody on an outside channel by their address on it, and by an email address', () => {
  expect(findContact(contacts, { channel: 'slack', address: 'U42' })).toBe(dana);
  expect(findContact(contacts, { channel: 'gmail', address: 'noa@local.test' })).toBe(noa);
  expect(findContact(contacts, { channel: 'whatsapp', address: 'U42' })).toBeUndefined();
});

it('a bare name, or nobody, finds no contact and has no identity', () => {
  expect(findContact(contacts, { name: 'Noa' })).toBeUndefined();
  expect(findContact(contacts, null)).toBeUndefined();
  expect(hasIdentity({ name: 'Noa' })).toBe(false);
  expect(hasIdentity({ channel: 'slack' })).toBe(false);
  expect(hasIdentity({ channel: 'slack', address: 'U42' })).toBe(true);
  expect(hasIdentity({ email: 'noa@local.test' })).toBe(true);
});
