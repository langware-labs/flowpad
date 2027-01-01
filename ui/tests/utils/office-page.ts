/** What the browser tests of the Office editors share. */
import { expect, type Page } from '@playwright/test';

/** The address that opens a file of this machine in an editor. */
export const editorUrl = (editor: string, file: string) =>
  `${process.env.FLOWPAD_UI_URL ?? 'http://localhost:4097'}/dock/assets/editor/${editor}/vfs/compute_node-%40local${encodeURI(file)}`;

/** Saves with the keyboard, and waits until the file is written. */
export async function save(page: Page, kind: 'docx' | 'pptx') {
  await expect(page.getByTestId(`${kind}-save`)).toBeEnabled();
  await page.keyboard.press('ControlOrMeta+s');
  await expect(page.getByTestId(`${kind}-save`)).toBeDisabled();
}

/** Where a word is painted inside `root` (not in the comments panel, which quotes it too). */
export function wordBox(page: Page, root: string, word: string) {
  return page.evaluate(
    ([selector, text]) => {
      const walker = document.createTreeWalker(document.querySelector(selector)!, NodeFilter.SHOW_TEXT);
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
    },
    [root, word],
  );
}
