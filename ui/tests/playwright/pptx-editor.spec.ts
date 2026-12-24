/**
 * The .pptx editor in the real app, against a real backend (see RUN.md): the slides are typed
 * into and commented on as a person would, and each result is read back from the file on disk.
 */
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { expect, test, type Page } from '@playwright/test';
import { readPart } from '../utils/docx-fixture';
import { makePptx } from '../utils/pptx-fixture';
import { editorUrl, save, wordBox as findWord } from '../utils/office-page';

test.use({ viewport: { width: 1512, height: 862 } });

let file: string;
const textOf = async (part: string) =>
  (await readPart(new Uint8Array(fs.readFileSync(file)), `ppt/${part}.xml`)).replace(/<[^>]+>/g, '').trim();
const wordBox = (page: Page, word: string) => findWord(page, '.pptx-surface', word);
const notes = (page: Page) => page.getByRole('textbox', { name: 'Speaker notes' });

async function open(page: Page) {
  await page.goto(editorUrl('pptx', file));
  await expect.poll(() => wordBox(page, 'supplier').catch(() => null)).not.toBeNull();
}

test.beforeEach(async ({ page }) => {
  file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'pptx-editor-')), 'plan.pptx');
  fs.writeFileSync(file, await makePptx([['תוכנית שנתית', 'The supplier delivers in ten days'], ['Budget']]));
  await open(page);
});

async function typeAtEndOf(page: Page, word: string, text: string) {
  const { middle, y } = (await wordBox(page, word))!;
  await page.mouse.dblclick(middle, y);
  await page.keyboard.press('End');
  await page.keyboard.type(text);
}

test('typing on a slide and in its notes reaches the file on save, and only that', async ({ page }) => {
  await expect(page.getByTestId('pptx-save')).toBeDisabled();
  await typeAtEndOf(page, 'שנתית', ' חדשה');
  await save(page, 'pptx');
  expect(await textOf('slides/slide1')).toBe('תוכנית שנתית חדשהThe supplier delivers in ten days');
  expect(await textOf('slides/slide2')).toBe('Budget');

  // Saved with the caret still in the notes, which stays there to type on.
  await notes(page).click();
  await page.keyboard.type('Say hello');
  await save(page, 'pptx');
  expect(await textOf('notesSlides/notesSlide1')).toContain('Say hello');
  await page.keyboard.type(' first');
  await save(page, 'pptx');
  expect(await textOf('notesSlides/notesSlide1')).toContain('Say hello first');
});

test('a deck that cannot hold notes does not offer them', async ({ page }) => {
  await expect(notes(page)).toBeVisible();
  fs.writeFileSync(file, await makePptx([['The supplier']], { notesMaster: false }));
  await expect(page.getByRole('option')).toHaveCount(1);
  await expect(notes(page)).toHaveCount(0);
});

test('leaving with unsaved edits keeps them, notes being typed too', async ({ page }) => {
  await typeAtEndOf(page, 'supplier', ' or less');
  await notes(page).click();
  await page.keyboard.type('Pause here');
  await page.getByRole('button', { name: 'Home', exact: true }).click();
  await expect(page.getByTestId('pptx-editor')).toHaveCount(0);
  await page.goBack();
  await expect.poll(() => wordBox(page, 'less').catch(() => null)).not.toBeNull();
  await expect(notes(page)).toHaveText('Pause here');
  expect(await textOf('slides/slide1')).not.toContain('less');
  await save(page, 'pptx');
  expect(await textOf('slides/slide1')).toContain('ten days or less');
  expect(await textOf('notesSlides/notesSlide1')).toContain('Pause here');
});

test('add, reply to, resolve and delete comments, all kept in the file', async ({ page }) => {
  const comment = page.getByTestId('pptx-comment');
  const { middle, y } = (await wordBox(page, 'supplier'))!;
  await page.mouse.dblclick(middle, y);
  await page.mouse.dblclick(middle, y);
  await page.mouse.click(middle, y, { button: 'right' });
  await page.getByRole('menuitem', { name: 'Comment' }).click();
  await page.getByTestId('pptx-comment-new-text').fill('Which one? שלום');
  await page.getByTestId('pptx-comment-new-submit').click();
  await expect(comment).toContainText('supplier');
  await comment.getByTestId('pptx-comment-reply').click();
  await page.getByTestId('pptx-reply-text').fill('The first');
  await page.getByTestId('pptx-reply-submit').click();
  await comment.getByTestId('pptx-comment-resolve').click();
  await expect(comment).toHaveAttribute('data-resolved', 'true');
  await save(page, 'pptx');

  await open(page);
  await page.getByTestId('pptx-comments-toggle').click();
  await expect(comment).toHaveAttribute('data-resolved', 'true');
  await expect(comment).toContainText('Which one? שלום');
  await expect(comment.getByTestId('pptx-comment-reply-item')).toContainText('The first');
  await comment.getByTestId('pptx-comment-delete').click();
  await expect(comment).toHaveCount(0);
  await save(page, 'pptx');
  await open(page);
  await expect(comment).toHaveCount(0);
});

test('slide text is painted in the same places in a right-to-left app', async ({ page }) => {
  const places = async () => {
    const slide = (await page.locator('.pptx-surface svg').first().boundingBox())!;
    const words = await Promise.all(['The', 'supplier', 'days', 'תוכנית', 'שנתית'].map((word) => wordBox(page, word)));
    return words.map((box) => Math.round(((box!.middle - slide.x) / slide.width) * 200));
  };
  const leftToRight = await places();
  await page.evaluate(() => document.documentElement.setAttribute('dir', 'rtl'));
  expect(await places()).toEqual(leftToRight);
});

test('a markdown file loads no PowerPoint code', async ({ page }) => {
  const doc = path.join(path.dirname(file), 'notes.md');
  fs.writeFileSync(doc, '# Plain notes');
  const loaded: string[] = [];
  page.on('request', (request) => loaded.push(request.url()));
  await page.goto(editorUrl('markdown', doc));
  await expect(page.getByText('Plain notes').last()).toBeVisible();
  expect(loaded.filter((url) => /pptx-(runtime|editor\.dev)|PptxAssetEditor/.test(url))).toEqual([]);
});
