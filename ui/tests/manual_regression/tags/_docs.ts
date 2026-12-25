/** Documents with statements blocks, written into the active project for one test and deleted after it. */
import { expect, type APIRequestContext, type Page } from '@playwright/test';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';

import { activeProject, createProjectMarkdown, deleteMarkdown, type SeededMarkdown } from '../editor/_seed';
import { apiBase } from '../_shared/api';

export const byId = (page: Page, id: string) => page.getByTestId(id);
/** A block with a statement per basis; `dependsOn` are the tags it builds on. */
export const block = (tag: string, basis: string[], dependsOn: string[] = []) =>
  [
    '```statements',
    `tag: ${tag}`,
    ...(dependsOn.length ? ['depends_on:', ...dependsOn.map((dep) => `  - ${dep}`)] : []),
    'statements:',
    ...basis.map((b) => `  - text: A rule.\n    basis: ${b}`),
    '```',
  ].join('\n');

const seeded: SeededMarkdown[] = [];

/** Write a document under the header its create made (it carries the id), and index what was written. */
export async function seed(request: APIRequestContext, name: string, body: string): Promise<SeededMarkdown> {
  const doc = await createProjectMarkdown(request, name);
  seeded.push(doc);
  const [header] = readFileSync(doc.assetRef, 'utf8').match(/^---\n[\s\S]*?\n---\n/) ?? [''];
  writeFileSync(doc.assetRef, `${header}\n${body}\n`, 'utf8');
  const { id: project } = await activeProject(request);
  const indexed = await request.post(
    `${apiBase()}/api/v1/graph/compute_node/@local/fs-records/index?type=markdown&user=false&projects=${project}`,
  );
  expect(indexed.ok()).toBe(true);
  return doc;
}

export async function open(page: Page, doc: SeededMarkdown, mode: 'view' | 'editor') {
  await page.goto(`/dock/assets/editor/markdown/typeid/markdown-${doc.id}`);
  const chip = byId(page, `editor-mode-chip-${mode}`);
  await expect(chip).toBeEnabled({ timeout: 20_000 });
  await expect(page.locator('.milkdown h1')).toBeVisible();
  await expect(async () => {
    if ((await chip.getAttribute('data-mode-active')) !== 'true') await chip.click();
    await expect(chip).toHaveAttribute('data-mode-active', 'true', { timeout: 500 });
  }).toPass();
}

export async function deleteSeeded(request: APIRequestContext) {
  for (const doc of seeded.splice(0)) {
    rmSync(doc.assetRef, { force: true });
    await deleteMarkdown(request, doc.id);
  }
}
