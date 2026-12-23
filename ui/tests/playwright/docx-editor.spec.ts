/**
 * The .docx editor in the real app, against a real backend (see RUN.md): the page is typed
 * into and commented on as a person would, and each result is read back from the file on disk.
 */
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { expect, test, type Page } from '@playwright/test';
import { makeDocx, readPart, REVIEWED_BODY } from '../utils/docx-fixture';

const APP = process.env.FLOWPAD_UI_URL ?? 'http://localhost:4097';

test.use({ viewport: { width: 1512, height: 862 } });

let file: string;
const part = (name: string) => readPart(new Uint8Array(fs.readFileSync(file)), `word/${name}.xml`);
const bodyText = async () => (await part('document')).replace(/<[^>]+>/g, '').trim();

test.beforeEach(async ({ page }) => {
  file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'docx-editor-')), 'review.docx');
  fs.writeFileSync(file, await makeDocx(REVIEWED_BODY, { comments: true }));
  await page.goto(`${APP}/dock/assets/editor/docx/vfs/compute_node-%40local${encodeURI(file)}`);
  await expect(page.getByTestId('docx-comment')).toHaveCount(1);
  await expect.poll(() => wordBox(page, 'supplier')).not.toBeNull();
});

/** Where a word is painted on the page (the comments panel shows quotes of it too). */
function wordBox(page: Page, word: string) {
  return page.evaluate((text) => {
    const walker = document.createTreeWalker(
      document.querySelector('[data-testid="docx-editor"]')!,
      NodeFilter.SHOW_TEXT,
    );
    for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
      const start = node.data.indexOf(text);
      if (start < 0 || node.parentElement!.closest('aside')) continue;
      const range = document.createRange();
      range.setStart(node, start);
      range.setEnd(node, start + text.length);
      const { left, right, top, height } = range.getBoundingClientRect();
      return { left, right, middle: (left + right) / 2, y: top + height / 2 };
    }
    return null;
  }, word);
}

async function save(page: Page) {
  await expect(page.getByTestId('docx-save')).toBeEnabled();
  await page.keyboard.press('ControlOrMeta+s');
  await expect(page.getByTestId('docx-save')).toBeDisabled();
}

/** Put a new paragraph and some text in front of the paragraph that holds this word. */
async function typeBefore(page: Page, word: string, text: string) {
  const { left, y } = (await wordBox(page, word))!;
  await page.mouse.click(left + 1, y);
  await page.keyboard.press('Home');
  await page.keyboard.type('Preface');
  await page.keyboard.press('Enter');
  await page.keyboard.type(text);
}

/** The text between the document's first (0) or last (-1) pair of comment markers. */
async function commentedText(which: 0 | -1) {
  const stretches = (await part('document')).match(/<w:commentRangeStart.*?<w:commentRangeEnd/gs)!;
  return stretches.at(which)!.replace(/<[^>]+>|<w:commentRangeEnd/g, '');
}

async function writeComment(page: Page, on: string, text: string) {
  const word = (await wordBox(page, on))!;
  await page.mouse.dblclick(word.middle, word.y);
  await page.mouse.click(word.middle, word.y, { button: 'right' });
  await page.getByRole('menuitem', { name: 'Comment' }).click();
  await page.getByTestId('docx-comment-new-text').fill(text);
}

test('add, reply, resolve, reopen and delete comments, all kept in the file', async ({ page }) => {
  await writeComment(page, 'supplier', 'Which one? שלום');
  await page.getByTestId('docx-comment-new-submit').click();
  const added = page.getByTestId('docx-comment').filter({ hasText: 'Which one? שלום' });
  await expect(added).toContainText('supplier');

  const first = page.getByTestId('docx-comment').filter({ hasText: 'Can we make it seven?' });
  await first.getByTestId('docx-comment-reply').click();
  await first.getByTestId('docx-reply-text').fill('Agreed');
  await first.getByTestId('docx-reply-submit').click();
  await expect(first.getByTestId('docx-comment-reply-item')).toHaveCount(2);
  await first.getByTestId('docx-comment-resolve').click();
  await expect(first).toHaveAttribute('data-resolved', 'true');
  await save(page);
  expect(await part('comments')).toContain('Which one? שלום');
  expect(await part('comments')).toContain('Agreed');
  expect(await part('commentsExtended')).toContain('w15:done="1"');

  await page.reload();
  await expect(first).toHaveAttribute('data-resolved', 'true');
  await first.getByTestId('docx-comment-resolve').click();
  await expect(first).toHaveAttribute('data-resolved', 'false');
  await added.getByTestId('docx-comment-delete').click();
  await expect(added).toHaveCount(0);
  await save(page);
  expect(await part('comments')).not.toContain('Which one?');
  expect(await part('commentsExtended')).not.toContain('w15:done="1"');
  expect(await part('document')).toContain('<w:delText'); // the tracked deletion is still there
});

test('typing and new paragraphs keep each comment on its text', async ({ page }) => {
  await typeBefore(page, 'The', 'Note: ');
  await save(page);
  expect(await bodyText()).toContain('PrefaceNote: The supplier delivers within ten days of the order.');
  await page.reload();
  await expect(page.getByTestId('docx-comment')).toContainText('within ten days');
  expect(await commentedText(0)).toBe('within ten days');
});

test('leaving with unsaved edits keeps them: back on the file they are there to save', async ({ page }) => {
  await typeBefore(page, 'The', 'Note: ');
  await expect(page.getByTestId('docx-save')).toBeEnabled();
  await page.getByRole('button', { name: 'Home', exact: true }).click();
  await expect(page.getByTestId('docx-editor')).toHaveCount(0);
  await page.goBack();
  await expect(page.getByTestId('docx-comment')).toHaveCount(1);
  await expect.poll(() => wordBox(page, 'Preface')).not.toBeNull();
  expect(await bodyText()).not.toContain('Preface');
  await save(page);
  expect(await bodyText()).toContain('PrefaceNote: The supplier delivers within ten days of the order.');
});

test('a comment stays on its words when the document is edited before it is submitted', async ({ page }) => {
  await writeComment(page, 'Closing', 'Needed?');
  await typeBefore(page, 'Closing', 'The ');
  await page.getByTestId('docx-comment-new-submit').click();
  await expect(page.getByTestId('docx-comment').filter({ hasText: 'Needed?' })).toContainText('Closing');
  await save(page);
  expect(await commentedText(-1)).toBe('Closing');
});
