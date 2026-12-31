/**
 * The Calendar page over a stand-in Google Calendar. The runbook is the sibling `.md`.
 *
 * The stand-in (`tests/e2e/calendar_double.py`) is its own process: it serves the driver's own test double and, through
 * a control API, changes the events, fails on demand and plants or removes the machine's calendar sign-in.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { apiContext, REPO_ROOT } from '../_shared/api';

const NAME = 'Google Calendar';
const TEAM = 'team@group.test';
const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;

let api: APIRequestContext;
let double: ChildProcess;
let control = '';
let baseUrl = '';
const problems: string[] = [];

const tell = async <T>(route: string, data: unknown = {}): Promise<T> => {
  const res = await api.post(`${control}${route}`, { data });
  expect(res.ok(), `${route}: ${await res.text()}`).toBeTruthy();
  return (await res.json()) as T;
};

/** A timed event `days` from today at `hour`, as Google sends one. */
function event(id: string, summary: string, days: number, hour: number, more: object = {}) {
  const start = new Date();
  start.setDate(start.getDate() + days);
  start.setHours(hour, 0, 0, 0);
  const end = new Date(start.getTime() + 3_600_000);
  return {
    id,
    iCalUID: `${id}@google.test`,
    status: 'confirmed',
    summary,
    htmlLink: `https://calendar.test/event?eid=${id}`,
    start: { dateTime: start.toISOString(), timeZone: ZONE },
    end: { dateTime: end.toISOString(), timeZone: ZONE },
    organizer: { email: 'dana@acme.test', displayName: 'Dana Levi' },
    attendees: [
      { email: 'dana@acme.test', displayName: 'Dana Levi', responseStatus: 'accepted' },
      { email: 'noa@acme.test', displayName: 'Noa Bar', self: true, responseStatus: 'accepted' },
    ],
    ...more,
  };
}

const REVIEW = event('review', 'Design review', 1, 14, { location: 'Room 4', hangoutLink: 'https://meet.test/abc' });
const PLANNING = event('planning', 'Release planning', 2, 15, {
  attendees: [{ email: 'noa@acme.test', self: true, responseStatus: 'needsAction' }],
});
const FOCUS = event('focus', 'Focus time', 3, 9);
const RETRO = event('retro', 'Sprint retro', -3, 16);

const setEvents = (events: object[]) =>
  tell('/calendars', {
    me: { name: 'noa@acme.test', events },
    [TEAM]: { name: 'Team', events: [event('allhands', 'Team all-hands', 4, 12)] },
  });

const rows = (page: Page) => page.getByTestId('calendar-entry-row');
const row = (page: Page, title: string) => rows(page).filter({ hasText: title });
const mark = (page: Page, name = NAME) => page.locator(`[data-testid=calendar-mark][title^="${name}"]`);

async function removeCalendars() {
  const listed = (await (await api.get('/api/v1/graph/data_source')).json()).data as { id: string; provider: string }[];
  for (const s of listed.filter((r) => r.provider === 'google_calendar')) await api.delete(`/api/v1/graph/data_source/${s.id}`);
}

/** The list of what is coming up: the scenario's own view (the bare address opens the week). */
async function open(page: Page, route = '/dock/calendar?view=upcoming') {
  await page.goto(route);
  await expect(page.getByTestId('calendar-view')).toBeVisible();
}

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  api = await apiContext();
  double = spawn('uv', ['run', 'python', 'tests/e2e/calendar_double.py'], {
    cwd: REPO_ROOT,
    env: process.env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  control = await new Promise<string>((resolve, reject) => {
    let out = '';
    let err = '';
    double.stderr!.on('data', (chunk) => (err += String(chunk)));
    double.stdout!.on('data', (chunk) => {
      out += String(chunk);
      const line = out.split('\n').find((l) => l.includes('"control"') && l.endsWith('}'));
      if (line) resolve(JSON.parse(line).control);
    });
    double.on('exit', (code) => reject(new Error(`calendar double exited ${code}: ${err}`)));
  });
  baseUrl = (await (await api.get(`${control}/config`)).json()).base_url;
  await removeCalendars();
  await tell('/disconnect');
  await setEvents([REVIEW, PLANNING, FOCUS, RETRO]);
});

test.afterAll(async () => {
  await removeCalendars();
  if (control) {
    await tell('/disconnect');
    await tell('/shutdown');
  }
  double?.kill();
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

/** Points the open form at the stand-in. */
async function pointAtDouble(page: Page) {
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Advanced' }).click();
  await dialog.locator('#ds-base_url').fill(baseUrl);
  return dialog;
}

test('1. nothing connected', async ({ page }) => {
  await page.goto('/dock/stream_inbox');
  const rail = page.locator('[data-rail-item]');
  await expect(rail.filter({ has: page.locator('svg') }).first()).toBeVisible();
  const order = await rail.evaluateAll((items) => items.map((i) => i.getAttribute('data-rail-item')));
  expect(order.indexOf('calendar')).toBe(order.indexOf('stream_inbox') + 1);
  await page.locator('[data-rail-item=calendar]').click();
  await expect(page).toHaveURL(/\/dock\/calendar$/);
  await page.getByTestId('calendar-upcoming').click();
  await expect(page.getByText('Nothing coming up')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Flowpad — your own events/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Automations — when your automations run/ })).toBeVisible();
  await expect(page.getByTestId('connect-calendar')).toHaveText(['Connect Google Calendar', 'Connect Outlook Calendar']);

  await page.getByTestId('calendar-add').click();
  const offered = page.getByRole('dialog').locator('[data-testid^=provider-]');
  const ids = (els: Element[]) => els.map((el) => el.getAttribute('data-testid')).sort();
  await expect.poll(() => offered.evaluateAll(ids)).toEqual(['provider-google_calendar', 'provider-outlook_calendar']);
});

test('2. add it, finish the sign-in later', async ({ page }) => {
  await open(page);
  await page.getByTestId('connect-calendar').filter({ hasText: NAME }).click();
  const dialog = await pointAtDouble(page);
  await expect(dialog.getByTestId('ds-scope')).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Add source' }).click();
  await expect(dialog.getByRole('button', { name: 'Connect Google' })).toBeVisible();
  await dialog.getByTestId('ds-setup-later').click();
  await expect(page.getByTestId('channel-warnings-chip')).toHaveAttribute('title', '1 calendar needs attention');
  await expect(mark(page)).toHaveCount(0);
});

test('3. signed in, the entries arrive by day', async ({ page }) => {
  await open(page);
  await tell('/connect');
  await page.getByTestId('channel-warnings-chip').click();
  await page.getByTestId('attached-channel-verify').click();
  await expect(page.getByTestId('source-setup-dialog')).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0); // set up: it closes itself, and the entries come unasked
  await expect(rows(page)).toHaveCount(3);
  await expect(page.getByTestId('calendar-day').first()).toContainText('Tomorrow');
  await expect(row(page, 'Release planning').getByTestId('calendar-entry-chip')).toHaveText('Not answered');
  await page.getByTestId('calendar-past').click();
  await expect(rows(page)).toHaveCount(1);
  await expect(row(page, 'Sprint retro')).toBeVisible();
});

test('4. one entry', async ({ page }) => {
  await open(page);
  await row(page, 'Design review').click();
  const card = page.getByTestId('calendar-entry');
  for (const text of ['Room 4', 'Organized by Dana Levi', 'Noa Bar (you)', 'Google Calendar · Main calendar'])
    await expect(card).toContainText(text);
  await expect(card.getByTestId('calendar-entry-join')).toBeVisible();
  await expect(card.getByTestId('calendar-entry-open')).toHaveText('Open in Google');
  await page.reload();
  await expect(card).toContainText('Room 4');
  await page.goBack();
  await expect(card).toHaveCount(0);
  await open(page, '/dock/calendar/00000000-0000-4000-8000-000000000000');
  await expect(page.getByTestId('calendar-entry-gone')).toBeVisible();
});

test('5. answer an invitation', async ({ page }) => {
  const invited = (id: string, summary: string, days: number) =>
    event(id, summary, days, 12, {
      attendees: [
        { email: 'dana@acme.test', displayName: 'Dana Levi', responseStatus: 'accepted' },
        { email: 'noa@acme.test', displayName: 'Noa Bar', self: true, responseStatus: 'needsAction' },
      ],
    });
  const today = [invited('lunch', 'Team lunch', 0), invited('sync', 'Quick sync', 0)];
  await setEvents([REVIEW, PLANNING, FOCUS, RETRO, ...today, invited('later', 'Next week', 8)]);
  await open(page, '/dock/calendar?view=day');
  await page.getByTestId('calendar-refresh').click();
  const counter = page.locator('[data-rail-item=calendar]');
  await expect(counter).toHaveText('4');

  const pending = page.getByTestId('calendar-pending');
  await expect(pending).toHaveText('4 pending events');
  await pending.click();
  const waiting = page.getByTestId('calendar-pending-list').getByTestId('needs-you-item');
  await expect(waiting).toHaveText([/Today, .*/, /Today, .*/, /Release planning/, /Next week/]);
  await waiting.filter({ hasText: 'Release planning' }).click();
  const planned = new Date(PLANNING.start.dateTime).toLocaleDateString('en-CA');
  await expect(page).toHaveURL(new RegExp(`date=${planned}`));
  await page.getByTestId('calendar-upcoming').click();
  await pending.click();
  await waiting.filter({ hasText: 'Team lunch' }).click();
  const card = page.getByTestId('calendar-entry');
  const maybe = card.getByTestId('calendar-invite-tentative');
  await expect(maybe).toHaveAttribute('aria-pressed', 'false');
  await maybe.click();
  await expect(maybe).toHaveAttribute('aria-pressed', 'true');
  await expect(row(page, 'Team lunch').getByTestId('calendar-entry-chip')).toHaveText('Maybe');
  await expect(counter).toHaveText('3');
  await page.getByTestId('calendar-refresh').click();
  await page.reload();
  await expect(maybe).toHaveAttribute('aria-pressed', 'true');

  await row(page, 'Quick sync').click();
  await card.getByTestId('calendar-invite-declined').click();
  await expect(card.getByTestId('calendar-invite-declined')).toHaveAttribute('aria-pressed', 'true');
  await expect(counter).toHaveText('2');

  await pending.click();
  await waiting.filter({ hasText: 'Next week' }).hover();
  await waiting.getByRole('button', { name: 'No', exact: true }).click();
  await expect(waiting).toHaveText([/Release planning/]);
  await expect(counter).toHaveText('1');
  await page.keyboard.press('Escape');
  await expect(row(page, 'Next week').getByTestId('calendar-entry-chip')).toHaveText('Declined');
  await setEvents([REVIEW, FOCUS, RETRO]);
  await page.getByTestId('calendar-refresh').click();
  await expect(counter).toHaveText('');
  await expect(pending).toHaveCount(0);
  await setEvents([REVIEW, PLANNING, FOCUS, RETRO]);
  await page.getByTestId('calendar-refresh').click();
  await expect(rows(page)).toHaveCount(3);
});

test('6. what changes in Google changes here', async ({ page }) => {
  await open(page);
  await expect(rows(page)).toHaveCount(3);
  await setEvents([
    { ...REVIEW, summary: 'Design sign-off' },
    { ...PLANNING, ...(({ start, end }) => ({ start, end }))(event('x', '', 1, 10)) },
    event('added', 'Added in Google', 2, 11),
    RETRO,
  ]);
  await page.getByTestId('calendar-refresh').click();
  await expect(row(page, 'Focus time')).toHaveCount(0);
  await expect(rows(page)).toHaveText([/Release planning/, /Design sign-off/, /Added in Google/]);
});

test('7. failures keep the entries', async ({ page }) => {
  await open(page);
  await expect(rows(page)).toHaveCount(3);
  await tell('/fail', { status: 500, message: 'Backend Error' });
  await page.getByTestId('calendar-refresh').click();
  await expect(mark(page)).toHaveAttribute('title', /HTTP 500/);
  await expect(rows(page)).toHaveCount(3);
  await tell('/fail', { status: 401, message: 'Invalid Credentials' });
  await page.getByTestId('calendar-refresh').click();
  await expect(page.getByTestId('channel-warnings-chip')).toBeVisible();
  await expect(rows(page)).toHaveCount(3);
  await tell('/fail');
});

test('8. a second calendar', async ({ page }) => {
  await open(page);
  await page.getByTestId('calendar-add').click();
  await page.getByRole('dialog').getByTestId('provider-google_calendar').click();
  const dialog = await pointAtDouble(page);
  await dialog.locator('#ds-name').fill('Team calendar');
  const choice = dialog.getByTestId('ds-choice-calendar');
  const pick = async (shows: string) => {
    await choice.click();
    const option = page.getByTestId(`ds-choice-calendar-${TEAM}`);
    await option.click();
    await expect(choice).toHaveText(shows);
    await expect(option).toBeHidden(); // the list is a dialog of its own until it has closed
  };
  await pick('Team');
  await pick('Main calendar'); // picked again: cleared
  await pick('Team');
  await dialog.getByRole('button', { name: 'Add source' }).click();
  await expect(dialog).toBeHidden();
  await expect(row(page, 'Team all-hands')).toHaveCount(1);
  const others = (await rows(page).count()) - 1;

  await page.getByTestId('calendar-details').click();
  await page.getByRole('button', { name: 'Remove Team calendar' }).click();
  await page.getByRole('alertdialog').or(page.getByRole('dialog')).last().getByRole('button', { name: 'Delete' }).click();
  await expect(row(page, 'Team all-hands')).toHaveCount(0);
  await expect(rows(page)).toHaveCount(others);

  const asked = (await (await api.get(`${control}/requests`)).json()) as [string, string][];
  // The three answers of test 5 are all that was ever written.
  expect(asked.filter(([method]) => method !== 'GET').map(([method, at]) => `${method} ${at.split('/').pop()}`)).toEqual([
    'PATCH lunch',
    'PATCH sync',
    'PATCH later',
  ]);
});
