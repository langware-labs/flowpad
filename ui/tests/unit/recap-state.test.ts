/** Where a task's kept recap stands: what moved since, and what a run in progress or a failed one changes. */
import { describe, expect, it } from 'vitest';
import { needsRecap, recapState } from '@src/components/my-tasks/recap-state';

const RECAP = { recap: { task: 't', summary: 's' }, at: '2026-12-16T10:00:00Z', title: 'Ship', status: 'to_do', assignee: 'ami@x.com', messages: 3 };
const task = (over = {}) => ({ title: 'Ship', status: 'to_do', assignee: 'ami@x.com', recap: RECAP, ...over });
const run = (over = {}) => ({ call_id: 'r', state: 'completed', error: null, result: null, ...over }) as never;

describe('recapState', () => {
  it.each([
    ['no recap yet', task({ recap: null }), 3, undefined, { state: 'never' }, true],
    ['nothing moved', task(), 3, undefined, { state: 'current' }, false],
    ['its messages are still loading', task(), undefined, undefined, { state: 'checking' }, false],
    ['two more messages, and a new status', task({ status: 'done' }), 5, undefined, { state: 'stale', reason: { what: 'messages', count: 2 } }, true],
    ['a new status', task({ status: 'done' }), 3, undefined, { state: 'stale', reason: { what: 'status' } }, true],
    ['another owner', task({ assignee: 'bo@x.com' }), 3, undefined, { state: 'stale', reason: { what: 'owner' } }, true],
    ['nobody owns it now', task({ assignee: undefined }), 3, undefined, { state: 'stale', reason: { what: 'owner' } }, true],
    ['the same owner, now known by id too', task({ assignee_id: 'u-1' }), 3, undefined, { state: 'current' }, false],
    ['renamed', task({ title: 'Ship it' }), 3, undefined, { state: 'stale', reason: { what: 'title' } }, true],
    ['a run not read yet', task({ recap_call: 'r' }), 3, undefined, { state: 'updating' }, false],
    ['a run at work', task({ recap_call: 'r' }), 5, run({ state: 'running' }), { state: 'updating' }, false],
    ['a run cut by a restart', task({ recap_call: 'r' }), 5, run({ state: 'interrupted', error: 'stopped' }),
      { state: 'failed', error: 'stopped', reason: { what: 'messages', count: 2 } }, true],
    ['a run with no usable answer', task({ recap_call: 'r' }), 3, run({ result: { exit_code: 1, value: null, detail: 'not a recap' } }),
      { state: 'failed', error: 'not a recap', reason: undefined }, true],
  ])('%s', (_name, of, messages, call, state, needed) => {
    const got = recapState(of as never, messages, call);
    expect(got).toEqual(state);
    expect(needsRecap(got)).toBe(needed);
  });
});
