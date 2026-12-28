/**
 * An open conversation pulls its hub messages on open, and again only when it lists a message that is not here.
 * Each pull reads the whole message list from the hub: one per arriving message slowed every other answer down.
 */
import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cloudManager, dataManager, type ActionInfo, type FlowMessage } from '@sdk';
import { useConversationMessageSync } from '@src/components/conversation/useConversationMessageSync';

const CONVERSATION = '11111111-1111-4111-8111-111111111111';
const listed = (...ids: string[]) => ids.map((id) => ({ id }));
const here = (...ids: string[]) => listed(...ids) as FlowMessage[];

/** What each pull asked for: `undefined` is the whole conversation. */
let pulls: (string[] | undefined)[];

beforeEach(() => {
  pulls = [];
  vi.spyOn(dataManager, 'callAction').mockImplementation(async (action: ActionInfo) => {
    pulls.push((action.bodyParameters as { missing?: string[] }).missing);
    return undefined as never;
  });
});
afterEach(() => vi.restoreAllMocks());

const open = (pointers: { id: string }[], messages: FlowMessage[] | null) =>
  renderHook((props) => useConversationMessageSync(CONVERSATION, undefined, props.pointers, props.messages), {
    initialProps: { pointers, messages },
  });
const settled = () => new Promise((resolve) => setTimeout(resolve, 20));

it('pulls once on open, and not again for messages that arrive', async () => {
  const view = open([], null);
  view.rerender({ pointers: listed('m1'), messages: here('m1') });
  await settled();
  view.rerender({ pointers: listed('m1', 'm2'), messages: here('m1', 'm2') });
  await settled();
  expect(pulls).toEqual([undefined]);
});

it('pulls a listed message that is not here, once', async () => {
  const view = open(listed('m1'), here('m1'));
  await settled();
  view.rerender({ pointers: listed('m1', 'm2'), messages: here('m1') });
  await waitFor(() => expect(pulls).toEqual([undefined, ['m2']]));
  view.rerender({ pointers: listed('m1', 'm2', 'm3'), messages: here('m1', 'm3') });
  await settled();
  expect(pulls).toHaveLength(2);
});

it('pulls everything again when the hub is back: what was said meanwhile is not said again', async () => {
  open(listed('m1'), here('m1'));
  await settled();
  const pullsAfter = (status: string) => {
    cloudManager.emit('connection_status_changed', { status, error: null } as never);
    return pulls.length;
  };
  expect(['connected', 'verified', 'connecting', 'verified'].map(pullsAfter)).toEqual([2, 2, 2, 3]);
  expect(pulls).toEqual([undefined, undefined, undefined]);
});

it('asks for a missing message again when the hub could not be read', async () => {
  const view = open(listed('m1'), here('m1'));
  await settled();
  vi.mocked(dataManager.callAction).mockRejectedValueOnce(new Error('the hub could not be read'));
  view.rerender({ pointers: listed('m1', 'm2'), messages: here('m1') });
  await settled();
  expect(pulls).toEqual([undefined]);
  view.rerender({ pointers: listed('m1', 'm2', 'm3'), messages: here('m1', 'm3') });
  await waitFor(() => expect(pulls).toEqual([undefined, ['m2']]));
});

it('a message older than the loaded window is not missing', async () => {
  open(listed('old', 'm1', 'm2'), here('m1', 'm2'));
  await settled();
  expect(pulls).toEqual([undefined]);
});
