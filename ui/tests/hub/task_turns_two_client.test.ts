/**
 * Whose turn it is, across TWO instances (the 2026-12-08 two-machine run):
 *
 *   - a helper handing a task back to its asker either hands it back on both machines or changes
 *     nothing — a refused hand-back used to leave the new assignee written on both.
 *
 * Requires the local hub + the SHARE_INST_1 / SHARE_INST_2 pair. Skips otherwise.
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { trackForCleanup } from '../_cleanup';
import { getAliceCreds, getBobCreds, hubAvailable, hubJson, hubLogin } from './_hub';
import {
  HUB_INST_1 as INST_1,
  HUB_INST_2 as INST_2,
  getInstance,
  instanceAvailable,
  jsonApi,
  postApi,
  type ResolvedInstance,
} from './_instances';
import { pollUntil } from './_matrix';

let skipReason: string | null = null;
let alice: ResolvedInstance;
let bob: ResolvedInstance;
let bobToken = '';

const stamp = Date.now();
const taskOn = async (inst: ResolvedInstance, id: string) => (await jsonApi(inst.apiUrl, `/graph/task/${id}`))?.data;

beforeAll(async () => {
  const hub = await hubAvailable();
  if (!hub.ok) return void (skipReason = hub.reason ?? 'hub unreachable');
  if (!instanceAvailable(INST_1) || !instanceAvailable(INST_2)) {
    return void (skipReason = `launch ${INST_1} + ${INST_2} via scripts/instance_ctl.sh`);
  }
  const bobCreds = await getBobCreds();
  if (!(await getAliceCreds()) || !bobCreds) return void (skipReason = 'missing canonical ALICE/BOB credentials');
  alice = await getInstance(INST_1);
  bob = await getInstance(INST_2);
  bobToken = (await hubLogin(bobCreds.email, bobCreds.password)).token;
}, 30_000);

beforeEach((context: any) => {
  if (skipReason) context.skip();
});

describe('whose turn it is — two machines', () => {
  it('a helper hands a task back to its asker: on both machines, or nothing changes', async () => {
    const task = trackForCleanup(new alice.sdk.Task({ title: `hand back ${stamp}`, description: 'please look' }));
    await task.save();
    const given = await postApi(alice.apiUrl, `/graph/task/${task.id}/assign-task`, { email: bob.email, name: 'Bob' });
    expect(given.status, JSON.stringify(given)).toBe('SUCCESS');
    await pollUntil(async () => ((await taskOn(bob, task.id))?.assignee === bob.email ? true : null), 20_000, 'the task is on bob');

    const back = await postApi(bob.apiUrl, `/graph/task/${task.id}/assign-task`, { email: alice.email, name: 'Alice' });

    const holder = back.status === 'SUCCESS' ? alice.email : bob.email;
    expect((await taskOn(bob, task.id))?.assignee, `bob's copy after ${JSON.stringify(back).slice(0, 160)}`).toBe(holder);
    if (back.status === 'SUCCESS') {
      await pollUntil(async () => ((await taskOn(alice, task.id))?.assignee === holder ? true : null), 20_000, 'alice holds it again');
    } else {
      expect((await hubJson(bobToken, `/graph/task/${task.id}`))?.assignee, 'the hub copy').toBe(holder);
    }
  });
});
