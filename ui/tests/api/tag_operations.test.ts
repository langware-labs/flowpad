/**
 * The tag interface through the TS SDK against a live backend: the contract Python and HTTP run too
 * (`tests/fixtures/tag_ops_contract.json`; its Python runner is `tests/utils/tag_ops_contract.py`).
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { FlowMessage, Tag } from '@sdk';
import type { APIEntity } from '@sdk/APIEntity';
import apiClient from '@sdk/client';
import { Task } from '@sdk/entities/task';
import { beforeEach, describe, expect, it } from 'vitest';
import { errorMessage } from '@src/lib/error-message';
import { apiTestSetup, getTestSignupInfo } from '../utils/test-utils';

type Said = Record<string, any>;
type Item = APIEntity<any>;
type Step = { call: string; with: Said; answer?: unknown; error?: string };
type Scenario = {
  name: string;
  start?: { tags?: Said[]; items?: Record<string, string[]> };
  calls: Step[];
  items?: Record<string, string[]>;
  tree?: Record<string, Said | null>;
};

const { scenarios } = JSON.parse(
  readFileSync(resolve(__dirname, '../../../tests/fixtures/tag_ops_contract.json'), 'utf8'),
) as { scenarios: Scenario[] };

async function call(step: Step, items: Record<string, Item>): Promise<unknown> {
  const { name, new: to, detach, item, old, ...fields } = step.with;
  switch (step.call) {
    case 'usage':
      return Tag.usage(name);
    case 'define':
      return Tag.define(name, fields);
    case 'edit':
      return Tag.edit(name, fields);
    case 'rename':
      return Tag.rename(name, to);
    case 'remove':
      return (await Tag.remove(name, { detach })) ?? null;
    case 'replace':
      await items[item].replaceTag(old, to);
      return items[item].tags;
    default:
      throw new Error(`The contract has a call this runner does not know: ${step.call}`);
  }
}

const signupInfo = getTestSignupInfo();

beforeEach(async (context: any) => {
  await apiTestSetup(signupInfo, context.task.name);
});

describe('the tag contract', () => {
  it.each(scenarios.map((scenario) => [scenario.name, scenario] as const))('%s', async (_name, scenario) => {
    const root = `t${crypto.randomUUID().slice(0, 8)}`;
    const said = JSON.parse(JSON.stringify(scenario).replaceAll('$', root)) as Scenario;
    const items: Record<string, Item> = {};
    try {
      for (const { name, ...fields } of said.start?.tags ?? []) await Tag.define(name, fields);
      for (const [name, tags] of Object.entries(said.start?.items ?? {})) {
        items[name] =
          name === 'message' ? new FlowMessage({ text: name }) : new Task({ title: `e2etest-${root} ${name}` });
        await items[name].save();
        for (const tag of tags) await items[name].addTag(tag);
      }
      for (const step of said.calls) {
        const outcome = await call(step, items).then(
          (answer) => ({ answer }),
          (error: unknown) => ({ error: errorMessage(error, 'no reason given') }),
        );
        if (step.error) expect(outcome).toEqual({ error: expect.stringContaining(step.error) });
        else if (step.answer && !Array.isArray(step.answer)) expect(outcome).toMatchObject({ answer: step.answer });
        else expect(outcome).toEqual({ answer: step.answer });
      }
      for (const [name, tags] of Object.entries(said.items ?? {})) {
        const { type, id } = items[name].typeId;
        expect((await apiClient.get<{ tags: string[] }>(`/graph/${type}/${id}`))?.tags, name).toEqual(tags);
      }
      const tree = Object.fromEntries((await Tag.tree()).map((tag) => [tag.name, tag]));
      for (const [name, expected] of Object.entries(said.tree ?? {})) {
        if (expected === null) expect(tree).not.toHaveProperty([name]);
        else expect(tree[name], name).toMatchObject(expected);
      }
    } finally {
      for (const item of Object.values(items)) await item.delete();
      for (const tag of await Tag.tree()) {
        if (tag.name.startsWith(`${root}.`) && tag.id) await Tag.remove(tag.name).catch(() => undefined);
      }
    }
  });
});
