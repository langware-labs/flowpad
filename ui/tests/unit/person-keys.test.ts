/**
 * Who an address is: the TS twin of `person_key`, on the same table of cases Python runs
 * (tests/unit/test_one_person.py), and what follows from it for the shapes surfaces hold.
 */
import { describe, expect, it } from 'vitest';
import { accountOf, participantFromAccount, personKey, personKeys, samePerson, User, type AddressKind } from '@sdk';
import cases from '../../../tests/fixtures/person_keys.json';

it.each(cases)('$kind $channel "$address" is $key', ({ kind, channel, address, key }) => {
  expect(personKey(kind as AddressKind, channel, address)).toBe(key);
});

describe('one person', () => {
  const dana = new User({
    id: '11111111-1111-4111-8111-111111111111',
    user_id: 'hub-dana',
    email: 'Dana@acme.example',
    profiles: [{ channel: 'whatsapp', address: '972500000142' }],
    person_keys: ['email:dana@acme.example', 'flowpad:hub-dana', 'phone:972500000142'],
  });

  it.each([
    ['her hub id', { user_id: 'hub-dana' }],
    ['her row', { user_id: '11111111-1111-4111-8111-111111111111' }],
    ['her email, typed', 'dana@acme.example '],
    ['her email, on a mail channel', { channel: 'gmail', address: 'DANA@acme.example' }],
    ['her WhatsApp number', { channel: 'whatsapp', address: '972500000142' }],
    ['the same number on a call', { channel: 'voice', address: '+972 50-000-0142', address_kind: 'phone' as const }],
  ])('is found by %s', (_, who) => {
    expect(samePerson(who, dana)).toBe(true);
  });

  it.each([
    ['a bare name', { name: 'Dana' }],
    ['the same digits where they are no phone number', { channel: 'telegram', address: '972500000142' }],
    ['another Flowpad account with her email', { user_id: 'hub-other', email: 'dana@acme.example' }],
    ['nobody', null],
  ])('is not %s', (_, who) => {
    expect(samePerson(who, dana)).toBe(false);
  });
});

it('a group keeps a person by one account, and gives the same person back', () => {
  const people = [{ user_id: 'hub-dana', name: 'Dana' }, { email: 'bob@acme.example', name: 'Bob' }, { channel: 'slack', address: 'U42', name: 'Eve' }];
  expect(people.map(accountOf)).toEqual([
    { channel: 'flowpad', address: 'hub-dana', name: 'Dana' },
    { channel: 'email', address: 'bob@acme.example', name: 'Bob' },
    { channel: 'slack', address: 'U42', name: 'Eve' },
  ]);
  for (const person of people) expect(personKeys(participantFromAccount(accountOf(person)!))).toEqual(personKeys(person));
  expect(accountOf({ name: 'Only a name' })).toBeNull();
});
