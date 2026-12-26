/**
 * An asset passes between two people over a real hub: the conversation needs it, the one without it asks, the one
 * who has it shares, and it installs by itself once they approve that person.
 * The states and every asset type are `tests/unit/asset_exchange/`; here two machines and a hub are real. Somebody
 * who was offline is `tests/long_tests/test_asset_exchange_in_docker.py`.
 */
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

import { beforeAll, beforeEach, expect, it } from 'vitest';
import type { AssetExchangeLine, Conversation } from '@sdk';
import { trackForCleanup } from '../_cleanup';
import { hubAvailable } from './_hub';
import {
  getInstance,
  HUB_INST_1 as INST_1,
  HUB_INST_2 as INST_2,
  instanceAvailable,
  jsonApi,
  postApi,
  syncAssignedConversation,
  type ResolvedInstance,
} from './_instances';
import { pollUntil } from './_matrix';

let skipReason: string | null = null;
let alice: ResolvedInstance;
let bob: ResolvedInstance;

beforeAll(async () => {
  const hub = await hubAvailable();
  if (!hub.ok) return void (skipReason = hub.reason ?? 'hub unreachable');
  if (!instanceAvailable(INST_1) || !instanceAvailable(INST_2)) {
    return void (skipReason = `launch ${INST_1} + ${INST_2} via scripts/instance_ctl.sh`);
  }
  alice = await getInstance(INST_1);
  bob = await getInstance(INST_2);
}, 30_000);

beforeEach((context: any) => {
  if (skipReason) context.skip();
});

/** A skill in a new project of alice's: its typeid, and what its file says. */
async function aliceWritesSkill(name: string): Promise<{ typeid: string; text: string }> {
  const project = trackForCleanup(new alice.sdk.Project({ name: `exchange-${name}` } as any));
  await project.save();
  const root = (await jsonApi(alice.apiUrl, `/graph/project/${project.id}`)).data.fs_storage_mount_path as string;
  const file = path.join(root, '.claude', 'skills', name, 'SKILL.md');
  mkdirSync(path.dirname(file), { recursive: true });
  writeFileSync(file, `---\nname: ${name}\ndescription: exchange test\n---\n\nSay ${name}.\n`, 'utf-8');
  await postApi(alice.apiUrl, '/graph/compute_node/@local/fs-records/invalidate', { paths: [file] });
  const row = await pollUntil(async () => {
    const rows = (await jsonApi(alice.apiUrl, `/graph/skill?name=${name}`)).data as any[];
    return rows?.find((s) => s.name === name) ?? null;
  }, 15_000, 'the skill is indexed on alice');
  return { typeid: `skill-${row.id}`, text: readFileSync(file, 'utf-8') };
}

/** One person's line for the asset, once it reads `state`. */
const lineOf = (who: ResolvedInstance, conversationId: string, typeid: string, state: AssetExchangeLine['state']) =>
  pollUntil(async () => {
    const lines = await new who.sdk.AssetExchange(conversationId).list({ wait: true });
    return lines.find((line) => line.asset.typeid === typeid && line.state === state) ?? null;
  }, 20_000, `${who.name}'s line is ${state}`);

const fileOf = async (who: ResolvedInstance, typeid: string): Promise<string> =>
  path.join((await jsonApi(who.apiUrl, `/graph/skill/${typeid.slice('skill-'.length)}`)).data.asset_ref, 'SKILL.md');

/** Whether bob approves alice: until then nothing she sends runs, or installs, by itself. */
const bobApprovesAlice = async (trusted: boolean) => {
  const { login } = (await jsonApi(alice.apiUrl, '/cloud/status')).data;
  const contact = await bob.sdk.User.addContact({ user_id: login.principal.id, name: alice.name });
  await contact.setTrusted(trusted);
};

async function together(): Promise<Conversation> {
  const conversation = trackForCleanup(new alice.sdk.Conversation({ title: `exchange ${randomUUID().slice(0, 8)}` }));
  await conversation.save();
  await conversation.share([bob.email]);
  await syncAssignedConversation(bob, conversation.id);
  // Bob keeps it in a project of his, so what he installs lands there and not in this computer's home folder.
  const project = trackForCleanup(new bob.sdk.Project({ name: `exchange-${conversation.id.slice(0, 8)}` } as any));
  await project.save();
  const held = (await bob.sdk.Conversation.getById(conversation.id))!;
  held.project_id = project.id;
  await held.save();
  return conversation;
}

it('asked for, shared, installed once the sender is approved, removed and installed again', async () => {
  await bobApprovesAlice(false);
  const skill = await aliceWritesSkill(`notes-${randomUUID().slice(0, 8)}`);
  const conversation = await together();
  const [mine, theirs] = [new alice.sdk.AssetExchange(conversation.id), new bob.sdk.AssetExchange(conversation.id)];

  await mine.need(skill.typeid);
  expect((await lineOf(bob, conversation.id, skill.typeid, 'not_found')).needed).toBe(true);

  await theirs.request(skill.typeid);
  await lineOf(bob, conversation.id, skill.typeid, 'requested');
  const asked = await pollUntil(async () => {
    const [line] = await mine.list();
    return line.requesters.length ? line : null;
  }, 20_000, 'alice sees that bob asks');
  expect(asked).toMatchObject({ state: 'available', local: skill.typeid, removable: false });

  await mine.share(skill.typeid);
  await lineOf(bob, conversation.id, skill.typeid, 'install');
  await bobApprovesAlice(true);
  const here = await lineOf(bob, conversation.id, skill.typeid, 'available');
  expect(here).toMatchObject({ source: 'conversation', removable: true });
  const file = await fileOf(bob, here.local);
  expect(readFileSync(file, 'utf-8')).toBe(skill.text);
  expect((await mine.list())[0]).toMatchObject({ requesters: [], shared_with: [expect.any(String)] });

  await theirs.remove(skill.typeid);
  expect(existsSync(file)).toBe(false);
  await lineOf(bob, conversation.id, skill.typeid, 'install');
  await theirs.install(skill.typeid);
  await lineOf(bob, conversation.id, skill.typeid, 'available');
  await theirs.remove(skill.typeid);
}, 90_000);
