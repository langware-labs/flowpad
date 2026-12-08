/**
 * The TS SDK's profile and trust methods: each calls its backend action with the right target and
 * body, and takes the answered row back into the entity it was called on.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { dataManager, FlowMessage, User, type ActionInfo } from '@sdk';

const ID = '11111111-1111-4111-8111-111111111111';
const calls = (spy: { mock: { calls: unknown[][] } }) =>
  spy.mock.calls.map(([a]) => {
    const action = a as ActionInfo;
    return [action.name, action.targetEntity?.type ?? null, action.targetEntity?.id ?? null, action.bodyParameters];
  });

afterEach(() => vi.restoreAllMocks());

describe('contact profiles in the SDK', () => {
  it('addContact, setTrusted and addProfile call their actions and adopt the answered row', async () => {
    const spy = vi.spyOn(dataManager, 'callAction');
    spy.mockResolvedValueOnce({ id: ID, name: 'Gadi', profiles: [{ channel: 'gmail', address: 'gadi@x.example' }] });
    const contact = await User.addContact({ name: 'Gadi', channel: 'gmail', address: 'gadi@x.example' });
    expect(contact).toBeInstanceOf(User);
    expect(contact.trusted).toBe(false);

    spy.mockResolvedValueOnce({ id: ID, trusted: true });
    await contact.setTrusted(true);
    expect(contact.trusted).toBe(true);

    spy.mockResolvedValueOnce({
      id: ID,
      profiles: [...contact.profiles, { channel: 'whatsapp', address: '+972500000000' }],
    });
    await contact.addProfile('whatsapp', '+972500000000');
    expect(contact.profiles).toHaveLength(2);

    expect(calls(spy)).toEqual([
      ['contact-add', null, null, { name: 'Gadi', channel: 'gmail', address: 'gadi@x.example' }],
      ['trust', 'user', ID, { trusted: true }],
      ['add-profile', 'user', ID, { channel: 'whatsapp', address: '+972500000000' }],
    ]);
  });

  it('holds: a profile on the same channel whatever the case, or the contact email; never another channel', () => {
    const contact = new User({
      id: ID,
      email: 'dana@acme.example',
      profiles: [{ channel: 'slack', address: 'U123ABC' }],
    });
    expect(contact.holds('slack', ' u123abc ')).toBe(true);
    expect(contact.holds('teams', 'U123ABC')).toBe(false);
    expect(contact.holds('gmail', 'Dana@Acme.example')).toBe(true);
    expect(contact.holds('gmail', 'someone@else.example')).toBe(false);
  });

  it('a held message says so, and Run once / Run always call their actions and take the new state', async () => {
    const message = new FlowMessage({
      id: ID,
      message_processing: { classification: 'blocked', assignments: {}, queue: [], suppressed_tags: [] },
    });
    expect(message.automationBlocked).toBe(true);
    const pending = { classification: 'pending', assignments: {}, queue: [], suppressed_tags: [] };
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ tags: [], message_processing: pending });

    await message.runOnce();
    expect(message.automationBlocked).toBe(false);
    await message.runAlways();
    expect(calls(spy)).toEqual([
      ['run-once', 'flow_message', ID, {}],
      ['run-always', 'flow_message', ID, {}],
    ]);
  });
});
