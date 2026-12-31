/**
 * The Calendar's Day and Week views. The runbook is the sibling `.md`.
 *
 * It writes only to the person's own Flowpad calendar, and removes what it made. The guest is whoever else the
 * instance knows on its hub; an instance that knows nobody (signing in brings no contacts) is given one.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { apiContext } from '../_shared/api';

const TITLE = 'Views scenario — launch checklist';
const HOUR = 46; // one hour of the grid, in pixels

let api: APIRequestContext;
let calendarId = '';
let guest = '';
let addedContactId = '';
const problems: string[] = [];

const pad = (n: number) => String(n).padStart(2, '0');
const key = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const inDays = (n: number) => {
  const d = new Date();
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
};

const data = async <T>(res: Promise<{ json: () => Promise<unknown> }>) =>
  ((await (await res).json()) as { data: T }).data;

type Kept = { id: string; name: string };
const kept = async (): Promise<Kept[]> => {
  const listed = await data<{ items: Kept[] }>(
    api.post(`/api/v1/graph/data_source/${calendarId}/items`, { data: { limit: 200 } }),
  );
  return listed.items.filter((i) => i.name === TITLE);
};
/** The hours the made event starts and ends at, as the calendar holds them. */
const hours = async (): Promise<number[]> => {
  const [made] = await kept();
  const entry = await data<{ data: { start: string; end: string } }>(api.get(`/api/v1/graph/source_item/${made.id}`));
  return [new Date(entry.data.start).getHours(), new Date(entry.data.end).getHours()];
};
type Contact = { id: string; name?: string | null; email?: string | null; user_id?: string | null };
/** The runner's second hub user, else an address: an invitation needs no account behind it. */
const newContact: Omit<Contact, 'id'> = process.env.QA_BOB_EMAIL
  ? { name: 'Calendar Guest', email: process.env.QA_BOB_EMAIL.trim().toLowerCase(), user_id: process.env.QA_BOB_HUB_ID }
  : { name: 'Calendar Guest', email: 'calendar-guest@local.test' };
const isNewContact = (u: Contact) =>
  u.email === newContact.email || (!!u.user_id && u.user_id === newContact.user_id);

const removeMade = async () => {
  for (const item of await kept())
    await api.post(`/api/v1/graph/data_source/${calendarId}/delete_item`, { data: { item_id: item.id } });
};

const grid = (page: Page) => page.getByTestId('calendar-grid');
const column = (page: Page, day: Date) => page.locator(`[data-testid=calendar-grid-day][data-day="${key(day)}"]`);
const block = (page: Page) => page.getByTestId('calendar-grid-event').filter({ hasText: TITLE });
const dialog = (page: Page) => page.getByTestId('new-event-dialog');

/** The first day of the week after this one, as the grid shows it. */
async function nextWeek(page: Page): Promise<Date> {
  await page.getByTestId('calendar-grid-next').click();
  const first = await page.getByTestId('calendar-grid-day').first().getAttribute('data-day');
  const [y, m, d] = first!.split('-').map(Number);
  return new Date(y, m - 1, d);
}

/** A point of `day`'s column, `hour` hours after midnight. */
async function point(page: Page, day: Date, hour: number) {
  const box = (await column(page, day).boundingBox())!;
  return { x: box.x + box.width / 2, y: box.y + hour * HOUR };
}

async function drag(page: Page, from: { x: number; y: number }, to: { x: number; y: number }) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 4 });
  await page.mouse.move(to.x, to.y, { steps: 4 });
  await page.mouse.up();
}

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  api = await apiContext();
  const sources = await data<{ id: string; provider: string }[]>(api.get('/api/v1/graph/data_source'));
  calendarId = sources.find((s) => s.provider === 'flow_calendar')!.id;
  const me = (await data<{ login: { principal: { id: string } } }>(api.get('/api/v1/cloud/status'))).login.principal.id;
  const people = await data<Contact[]>(api.get('/api/v1/graph/user'));
  // Adding somebody already there would rename them, so they are used as they are.
  const known = people.find((u) => u.name && u.user_id !== me && ((u.email && u.user_id) || isNewContact(u)));
  if (known) {
    guest = known.name ?? '';
  } else {
    const added = await data<Contact | null>(api.post('/api/v1/graph/contact-add', { data: newContact }));
    guest = added?.name ?? '';
    // A row that was there without a name is not ours to remove.
    if (added && !people.some((u) => u.id === added.id)) addedContactId = added.id;
  }
  expect(guest, 'the instance knows somebody to invite').toBeTruthy();
  await removeMade();
});

test.afterAll(async () => {
  if (addedContactId) await api.delete(`/api/v1/graph/user/${addedContactId}`);
  await removeMade();
  await api.dispose();
});

test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on('pageerror', (e) => problems.push(`pageerror ${e.message}`));
  page.on('console', (m) => m.type() === 'error' && problems.push(`console ${m.text()}`));
  page.on('response', (r) => r.status() >= 400 && problems.push(`${r.status()} ${r.url()}`));
  await page.addInitScript(() => {
    try {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    } catch {
      /* sandboxed frame */
    }
  });
});

test.afterEach(() => {
  expect(problems, 'console errors or failed requests').toEqual([]);
});

test('1. four views, one address', async ({ page }) => {
  await page.goto('/dock/calendar');
  await expect(grid(page)).toHaveAttribute('data-view', 'week');
  await expect(page.getByRole('tab')).toHaveText(['Day', 'Week', 'Upcoming', 'Past']);
  await expect(page.getByTestId('calendar-grid-day')).toHaveCount(7);

  await page.getByTestId('calendar-tab-day').click();
  await expect(page).toHaveURL(/view=day/);
  await expect(page.getByTestId('calendar-grid-day')).toHaveCount(1);
  await expect(column(page, inDays(0))).toBeVisible();
  await expect(page.getByTestId('calendar-grid-now')).toHaveCount(1);

  await page.getByTestId('calendar-tab-week').click();
  await expect(page).toHaveURL(/\/dock\/calendar$/);
  await page.getByTestId('calendar-upcoming').click();
  await expect(page).toHaveURL(/view=upcoming/);
  await expect(grid(page)).toHaveCount(0);

  await page.goto('/dock/calendar?view=past');
  await expect(page.getByTestId('calendar-past')).toHaveAttribute('aria-selected', 'true');
  await expect(grid(page)).toHaveCount(0);
});

test('2. go to a date', async ({ page }) => {
  await page.goto('/dock/calendar');
  const first = (await page.getByTestId('calendar-grid-day').first().getAttribute('data-day'))!;
  const next = await nextWeek(page);
  expect(Math.round((next.getTime() - new Date(`${first}T00:00`).getTime()) / 86_400_000)).toBe(7);
  await page.getByTestId('calendar-grid-previous').click();
  await expect(page.getByTestId('calendar-grid-day').first()).toHaveAttribute('data-day', first);
  await page.getByTestId('calendar-grid-next').click();
  await page.getByTestId('calendar-grid-today').click();
  await expect(column(page, inDays(0))).toBeVisible();

  // A date of the month: the day opens.
  const target = inDays(9);
  await page.getByTestId('calendar-grid-title').click();
  const month = page.getByTestId('calendar-month');
  const date = month.locator(`[data-day="${key(target)}"]`);
  if ((await date.count()) === 0) await month.getByRole('button', { name: 'Next month' }).click();
  await date.click();
  await expect(grid(page)).toHaveAttribute('data-view', 'day');
  await expect(page).toHaveURL(new RegExp(`date=${key(target)}`));
  await expect(column(page, target)).toBeVisible();
});

test('3. a new event from the grid', async ({ page }) => {
  await page.goto('/dock/calendar');
  const day = await nextWeek(page);
  const slot = await point(page, day, 14.4);
  await page.mouse.click(slot.x, slot.y);

  await expect(dialog(page).getByTestId('new-event-day')).toHaveValue(key(day));
  await expect(dialog(page).getByTestId('new-event-from')).toHaveValue('14:00');
  await expect(dialog(page).getByTestId('new-event-to')).toHaveValue('15:00');
  await expect(page.getByTestId('calendar-grid-draft')).toBeVisible();

  await dialog(page).getByTestId('new-event-title').fill(TITLE);
  const people = dialog(page).getByTestId('new-event-people');
  await people.click();
  await people.pressSequentially(guest);
  await dialog(page).getByText(guest, { exact: true }).first().click();
  await expect(dialog(page).locator('span.rounded-full')).toHaveText([guest]);
  await dialog(page).getByTestId('new-event-create').click();

  const card = page.getByTestId('calendar-entry');
  await expect(card).toContainText(TITLE);
  await expect(card).toContainText(`${guest} · Not answered`);
  await expect(block(page)).toBeVisible();
  await expect(block(page)).toHaveAttribute('data-movable', 'true');

  await page.getByTestId('calendar-upcoming').click();
  await expect(page.getByTestId('calendar-entry-row').filter({ hasText: TITLE })).toBeVisible();
});

test('4. drag', async ({ page }) => {
  await page.goto('/dock/calendar');
  const day = await nextWeek(page);
  await expect(block(page)).toBeVisible();

  // Over empty slots: a new event of that length.
  await drag(page, await point(page, day, 9), await point(page, day, 10.5));
  await expect(dialog(page).getByTestId('new-event-from')).toHaveValue('09:00');
  await expect(dialog(page).getByTestId('new-event-to')).toHaveValue('10:30');
  await dialog(page).getByRole('button', { name: 'Cancel' }).click();

  expect(await hours()).toEqual([14, 15]);

  // The block, two hours down.
  let box = (await block(page).boundingBox())!;
  await drag(page, { x: box.x + box.width / 2, y: box.y + 10 }, { x: box.x + box.width / 2, y: box.y + 10 + 2 * HOUR });
  await expect.poll(hours).toEqual([16, 17]);
  await expect.poll(async () => Math.round(((await block(page).boundingBox())!.y - box.y) / HOUR)).toBe(2);

  // Its lower edge, an hour down — once the drop is saved (the lifted copy is gone).
  await expect(page.getByTestId('calendar-grid-moving')).toHaveCount(0);
  await block(page).scrollIntoViewIfNeeded();
  box = (await block(page).boundingBox())!;
  const edge = { x: box.x + box.width / 2, y: box.y + box.height - 2 };
  await drag(page, edge, { x: edge.x, y: edge.y + HOUR });
  await expect.poll(hours).toEqual([16, 18]);
  await expect.poll(async () => Math.round(((await block(page).boundingBox())!.height - box.height) / HOUR)).toBe(1);
});
