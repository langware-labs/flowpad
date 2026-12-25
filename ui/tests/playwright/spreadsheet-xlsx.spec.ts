/**
 * The .xlsx editor in the real app, against a real backend (see RUN.md).
 *
 * The grid is a canvas, so what a cell shows cannot be read from the DOM. Each
 * check goes to the strongest thing that can be observed instead:
 *  - a cell's fill → the pixel the canvas painted there;
 *  - an edit, its save, and the recalculation it caused → the file on disk, read
 *    back with ExcelJS (the formulas' cached results are the ones the grid computed);
 *  - "nothing changed" (a read-only workbook) → the same pixels and the same bytes.
 *
 * Cell positions are offsets inside the grid for a 1512×862 viewport: Univer's ribbon,
 * formula bar and headers have fixed heights, and the fixture sets the column widths.
 */
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { fileURLToPath } from 'url';
import ExcelJS from 'exceljs';
import { expect, test, type Page } from '@playwright/test';

const APP = process.env.FLOWPAD_UI_URL ?? 'http://localhost:4097';
const FIXTURES = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'fixtures', 'xlsx');

test.use({ viewport: { width: 1512, height: 862 } });

let workDir: string;

test.beforeEach(async ({ page }) => {
  workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xlsx-editor-'));
  // The app starts dark, and Univer's dark mode repaints cell fills: read colours in light.
  await page.addInitScript(() => localStorage.setItem('theme', 'light'));
});

function seed(name: string): string {
  const target = path.join(workDir, name);
  fs.copyFileSync(path.join(FIXTURES, name), target);
  return target;
}

async function openWorkbook(page: Page, file: string) {
  await page.goto(`${APP}/dock/assets/editor/spreadsheet/vfs/compute_node-%40local${encodeURI(file)}`);
  await expect(page.locator('[data-testid="xlsx-grid"] canvas').first()).toBeVisible();
}

/** Viewport point at an offset inside the grid. */
async function at(page: Page, dx: number, dy: number): Promise<{ x: number; y: number }> {
  const box = (await page.getByTestId('xlsx-grid').boundingBox())!;
  return { x: box.x + dx, y: box.y + dy };
}

/** The colour the grid's canvas painted at a viewport point, as `r,g,b`. */
async function pixel(page: Page, point: { x: number; y: number }): Promise<string> {
  return page.evaluate(({ x, y }) => {
    const canvas = document
      .elementsFromPoint(x, y)
      .find((el): el is HTMLCanvasElement => el instanceof HTMLCanvasElement);
    if (!canvas) return 'no canvas';
    const rect = canvas.getBoundingClientRect();
    const sx = canvas.width / rect.width;
    const sy = canvas.height / rect.height;
    const data = canvas.getContext('2d')!.getImageData(Math.round((x - rect.left) * sx), Math.round((y - rect.top) * sy), 1, 1).data;
    return `${data[0]},${data[1]},${data[2]}`;
  }, point);
}

async function readCells(file: string, refs: string[]): Promise<Record<string, unknown>> {
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.readFile(file);
  return Object.fromEntries(refs.map((ref) => [ref, wb.worksheets[0].getCell(ref).value]));
}

// invoice.xlsx, offsets inside the grid: B6 (the yellow USD/NIS rate), C16 (blue, calculated), G3 (empty).
const B6 = [333, 258] as const;
const B6_FILL = [300, 263] as const; // inside B6, left of its right-aligned number
const C16_FILL = [440, 503] as const;
const EMPTY = [1050, 190] as const;

const unsaved = (page: Page) => page.locator('[data-testid="asset-editor-header"] [title="Unsaved changes"]');

/** Type into B6 once the workbook is painted. */
async function typeIntoB6(page: Page, value: string) {
  await expect.poll(async () => pixel(page, await at(page, ...B6_FILL))).toBe('255,255,0');
  const { x, y } = await at(page, ...B6);
  await page.mouse.click(x, y);
  await page.keyboard.type(value);
  await page.keyboard.press('Enter');
  await expect(unsaved(page)).toHaveCount(1);
}

test.describe('xlsx editor', () => {
  test('shows the workbook as Excel does and saves an edit back into the file', async ({ page }) => {
    const file = seed('invoice.xlsx');
    await openWorkbook(page, file);

    // Fills from the file: an input cell is yellow, a calculated one blue.
    await expect.poll(async () => pixel(page, await at(page, ...B6_FILL))).toBe('255,255,0');
    await expect.poll(async () => pixel(page, await at(page, ...C16_FILL))).toBe('189,215,238');

    // Opening is not an edit — even though the formula engine has just filled results in.
    await expect(page.getByTestId('xlsx-save')).toBeDisabled();
    await expect(unsaved(page)).toHaveCount(0);

    // Change the USD/NIS rate from 3 to 3.5.
    await typeIntoB6(page, '3.5');
    await expect(page.getByTestId('xlsx-save')).toBeEnabled();

    await page.getByTestId('xlsx-save').click();
    await expect(unsaved(page)).toHaveCount(0);
    await expect(page.getByTestId('xlsx-save-error')).toHaveCount(0);

    const saved = await readCells(file, ['B6', 'B7', 'C16', 'D16', 'E18']);
    expect(saved.B6).toBe(3.5);
    expect(saved.B7).toBe(0.18);
    expect(saved.C16).toMatchObject({ formula: 'IF(D11="Yes",C11/(1+$B$7),C11)' });
    // 48,000 / 1.18 * 3.5, and (that + 16,000 / 1.18) * 1.18 — recalculated by the grid.
    expect((saved.D16 as { result: number }).result).toBeCloseTo(142372.88, 2);
    expect(saved.E18).toMatchObject({ formula: 'SUM(E16:E17)' });
    expect((saved.E18 as { result: number }).result).toBeCloseTo(184000, 2);

    // The saved file opens again, styled as before.
    await page.reload();
    await expect(page.locator('[data-testid="xlsx-grid"] canvas').first()).toBeVisible();
    await expect.poll(async () => pixel(page, await at(page, ...B6_FILL))).toBe('255,255,0');
    await expect(unsaved(page)).toHaveCount(0);
  });

  test('Cmd/Ctrl-S saves while a cell was just edited', async ({ page }) => {
    const file = seed('invoice.xlsx');
    await openWorkbook(page, file);
    await typeIntoB6(page, '4');

    await page.keyboard.press('ControlOrMeta+s');
    await expect(unsaved(page)).toHaveCount(0);
    expect((await readCells(file, ['B6'])).B6).toBe(4);
  });

  test('an added sheet is saved, and so is what is typed into it afterwards', async ({ page }) => {
    const file = seed('invoice.xlsx');
    await openWorkbook(page, file);
    await expect.poll(async () => pixel(page, await at(page, ...B6_FILL))).toBe('255,255,0');

    const { height } = (await page.getByTestId('xlsx-grid').boundingBox())!;
    const plus = await at(page, 35, height - 18); // the "+" before the sheet tabs
    await page.mouse.click(plus.x, plus.y);
    await expect(unsaved(page)).toHaveCount(1);
    await page.getByTestId('xlsx-save').click();
    await expect(unsaved(page)).toHaveCount(0);

    const cell = await at(page, ...EMPTY);
    await page.mouse.click(cell.x, cell.y);
    await page.keyboard.type('4');
    await page.keyboard.press('Enter');
    await expect(unsaved(page)).toHaveCount(1);
    await page.keyboard.press('ControlOrMeta+s');
    await expect(unsaved(page)).toHaveCount(0);
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.readFile(file);
    expect(wb.worksheets.map((ws) => ws.name)).toEqual(['Invoice', 'Sheet1']);
    expect(JSON.stringify(wb.worksheets[1].getSheetValues())).toContain('4');
  });

  test('unsaved edits stay with their file when another one is opened', async ({ page }) => {
    const file = seed('invoice.xlsx');
    const other = path.join(path.dirname(file), `other-${Date.now()}.xlsx`);
    fs.copyFileSync(seed('multi-sheet.xlsx'), other);
    const untouched = fs.readFileSync(other);
    const grid = page.getByTestId('xlsx-grid');
    await openWorkbook(page, other);
    await openWorkbook(page, file);
    await page.getByText(path.basename(other), { exact: true }).click();
    await expect(grid).toContainText('Summary Sheet');
    await page.goBack();

    await expect(grid).not.toContainText('Summary Sheet');
    await typeIntoB6(page, '4');
    await page.goForward();
    await expect(grid).toContainText('Summary Sheet');
    await expect(unsaved(page)).toHaveCount(0);
    await page.goBack();
    await expect(unsaved(page)).toHaveCount(1);
    await page.getByTestId('xlsx-save').click();
    await expect(unsaved(page)).toHaveCount(0);
    expect((await readCells(file, ['B6'])).B6).toBe(4);
    expect(fs.readFileSync(other).equals(untouched)).toBe(true);
  });

  test('an agent changed the workbook meanwhile: Save asks, Discard shows its version', async ({ page }) => {
    const file = seed('invoice.xlsx');
    const agents = fs.readFileSync(path.join(FIXTURES, 'multi-sheet.xlsx'));
    await openWorkbook(page, file);
    await typeIntoB6(page, '4');
    fs.writeFileSync(file, agents);
    await page.getByTestId('xlsx-save').click();
    await expect(page.getByTestId('file-conflict')).toBeVisible();
    expect(fs.readFileSync(file).equals(agents), 'nothing written yet').toBe(true);

    await page.getByTestId('file-conflict-discard').click();
    await expect(page.getByTestId('xlsx-grid')).toContainText('Summary Sheet');
    await expect(page.getByTestId('file-conflict')).toHaveCount(0);
    await expect(unsaved(page)).toHaveCount(0);
  });

  test('opens a workbook with a chart read-only: nothing can be typed, nothing is written', async ({ page }) => {
    const file = seed('with-chart.xlsx');
    const before = fs.readFileSync(file);
    await openWorkbook(page, file);

    await expect(page.getByTestId('xlsx-readonly-badge')).toBeVisible();
    await expect(page.getByTestId('xlsx-readonly-badge')).toHaveAttribute('title', /charts/);
    await expect(page.getByTestId('xlsx-save')).toHaveCount(0);

    // with-chart.xlsx has no ribbon (read-only), so its cells sit higher: A1 = 3, B4 is empty.
    const a1 = await at(page, 100, 70);
    const b4 = await at(page, 200, 142);
    const park = await at(page, 700, 400);
    const region = { x: a1.x - 40, y: a1.y - 20, width: 260, height: 130 }; // A1:B4

    await page.mouse.click(park.x, park.y);
    await expect.poll(async () => pixel(page, a1)).not.toBe('no canvas');
    const shotBefore = await page.screenshot({ clip: region });

    await page.mouse.click(b4.x, b4.y);
    await page.keyboard.type('99');
    await page.keyboard.press('Enter');
    await page.mouse.click(a1.x, a1.y);
    await page.keyboard.press('Delete');
    await page.mouse.click(park.x, park.y);

    expect((await page.screenshot({ clip: region })).equals(shotBefore), 'A1:B4 looks exactly as before').toBe(true);
    await expect(unsaved(page)).toHaveCount(0);
    await page.keyboard.press('ControlOrMeta+s');
    expect(fs.readFileSync(file).equals(before), 'the file was not written').toBe(true);
  });

  test('lists every sheet of a multi-sheet workbook', async ({ page }) => {
    await openWorkbook(page, seed('multi-sheet.xlsx'));
    const grid = page.getByTestId('xlsx-grid');
    await expect(grid.getByText('Data', { exact: true })).toBeVisible();
    await expect(grid.getByText('Summary Sheet', { exact: true })).toBeVisible();
    await grid.getByText('Summary Sheet', { exact: true }).click();
    await expect(unsaved(page)).toHaveCount(0); // switching sheets is not an edit
  });

  test('follows the dark theme: no white page behind the grid', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('theme', 'dark'));
    await openWorkbook(page, seed('invoice.xlsx'));
    await expect(page.locator('html')).toHaveClass(/univer-dark/);
    await expect.poll(async () => pixel(page, await at(page, ...B6_FILL))).not.toBe('no canvas');

    const [r, g, b] = (await pixel(page, await at(page, ...EMPTY))).split(',').map(Number);
    expect(Math.max(r, g, b), `empty cell is dark, got ${r},${g},${b}`).toBeLessThan(80);
    const background = await page.evaluate(
      () => getComputedStyle(document.querySelector('[data-testid="xlsx-grid"]')!).color,
    );
    expect(background).not.toBe('rgb(0, 0, 0)'); // text is light on the dark theme
  });
});
