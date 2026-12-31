/**
 * Project stakeholders in the browser — the runbook is `project_stakeholders.md`.
 * Slack is the loopback double hosted by `tests/e2e/channel_doubles.py`, spawned here.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { REPO_ROOT, apiContext, apiOrigin, configuredFileEnv } from '../_shared/api';

const nonce = Math.random().toString(36).slice(2, 8);
const ROOM = `#room-${nonce}`;
let api: APIRequestContext;
let doubles: ChildProcessWithoutNullStreams | undefined;
let control = '';
let projectId = '';
let sourceId = '';
let conversationId = '';
let person: Address | undefined;
let room: Address | undefined;

type Address = {
  channel: string;
  address: string;
  name?: string | null;
};

type SyncedConversation = {
  id: string;
  channel_source_id?: string | null;
  room?: Address;
  participants?: Address[];
};

async function graph<T = Record<string, unknown>>(method: 'get' | 'post' | 'patch' | 'delete', route: string, data?: unknown): Promise<T> {
  const res = await api[method](`/api/v1${route}`, data === undefined ? undefined : { data });
  const json = await res.json();
  expect(res.ok() && json.status === 'SUCCESS', `${method} ${route}: ${JSON.stringify(json).slice(0, 300)}`).toBeTruthy();
  return json.data as T;
}

/** The source's conversation once it knows its room by name: the sync answers when the message is stored, its conversation follows on the bus. */
async function conversationOfSource(): Promise<SyncedConversation> {
  let found: SyncedConversation | undefined;
  await expect
    .poll(async () => {
      found = (await graph<SyncedConversation[]>('get', '/graph/conversation')).find((c) => c.channel_source_id === sourceId);
      return found?.room?.name;
    }, { message: `the source's conversation, in ${ROOM}` })
    .toBe(ROOM);
  if (!found) throw new Error(`no conversation in ${ROOM}`);
  return found;
}

async function open(page: Page, route: string) {
  await page.addInitScript(() => {
    try {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    } catch {
      /* sandboxed frame */
    }
  });
  await page.goto(route);
}

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  api = await apiContext();
  const users = await graph<Array<{ id: string; uname?: string }>>('get', '/graph/user');
  const me = users.find((u) => u.uname === 'local')?.id ?? '';
  projectId = (await graph<Array<{ id: string }>>('get', '/graph/project'))[0]?.id ?? '';
  expect(me && projectId, 'the instance needs its local user and a project').toBeTruthy();

  doubles = spawn('uv', ['run', 'python', 'tests/e2e/channel_doubles.py', '--backend', apiOrigin(), '--channels', 'slack'], {
    cwd: REPO_ROOT,
    env: { ...process.env, ...configuredFileEnv(), FLOW_INSTANCE: process.env.FLOW_INSTANCE || '', FLOWPAD_SKIP_DOTENV: 'true' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  control = await new Promise<string>((resolve, reject) => {
    let buffer = '';
    let stderr = '';
    doubles!.stdout.setEncoding('utf8');
    doubles!.stderr.setEncoding('utf8');
    doubles!.stdout.on('data', (chunk: string) => {
      buffer += chunk;
      const line = buffer.split('\n').find((l) => l.includes('"control"'));
      if (line) resolve((JSON.parse(line) as { control: string }).control);
    });
    doubles!.stderr.on('data', (chunk: string) => {
      stderr += chunk;
    });
    doubles!.on('exit', (code, signal) => {
      const detail = stderr.trim();
      reject(new Error(`channel doubles exited with ${code ?? signal}${detail ? `\n${detail}` : ''}`));
    });
  });
  const entry = ((await (await api.get(`${control}/channels`)).json()) as Record<string, { config: { channel: string }; fields?: object }>).slack;
  sourceId = (
    await graph<{ id: string }>('post', '/graph/data_source', {
      name: `stakeholders ${nonce}`,
      provider: 'slack',
      config: { ...entry.config, channel: { id: entry.config.channel, name: ROOM } },
      owner: `user-${me}`,
      ...(entry.fields ?? {}),
    })
  ).id;
  await graph('post', `/graph/data_source/${sourceId}/verify`, {});
  expect((await api.post(`${control}/deliver`, { data: { channel: 'slack', text: `hello ${nonce}` } })).ok()).toBeTruthy();
  const report = await graph<{ health?: string; error_detail?: string }>('post', `/graph/data_source/${sourceId}/sync`, {});
  expect(report.health, `sync ${report.error_detail ?? ''}`).toBe('ok');

  const conversation = await conversationOfSource();
  conversationId = conversation.id;
  room = conversation.room;
  person = conversation.participants?.[0];
  await graph('patch', `/graph/conversation/${conversationId}`, { project_id: projectId });
});

test.afterAll(async () => {
  for (const [kind, entry] of [['room', room], ['person', person]] as const) {
    if (entry) await api.post(`/api/v1/graph/project/${projectId}/stakeholders-detach`, { data: { kind, channel: entry.channel, address: entry.address } });
  }
  if (person) {
    // The person the walk trusted is untrusted again, so a second run on this instance starts where the first did.
    const found = await api.get(`/api/v1/graph/contacts?text=${encodeURIComponent(person.address)}`);
    const book = ((await found.json()) as { data?: { contacts?: { kind: string; id?: string }[] } }).data?.contacts ?? [];
    for (const c of book) if (c.kind === 'person') await api.post(`/api/v1/graph/user/${c.id}/trust`, { data: { trusted: false } });
  }
  if (conversationId) await api.delete(`/api/v1/graph/conversation/${conversationId}`);
  if (sourceId) await api.delete(`/api/v1/graph/data_source/${sourceId}`);
  if (doubles && control) {
    const exited = new Promise<void>((resolve) => doubles!.once('exit', () => resolve()));
    await api.post(`${control}/shutdown`).catch(() => undefined);
    await exited;
  }
  doubles?.kill();
  await api.dispose();
});

test('1. the room, in the stream inbox and on the conversation', async ({ page }) => {
  await open(page, '/dock/stream_inbox');
  const row = page.getByTestId('stream-inbox-conversation-row').filter({ hasText: nonce });
  await expect(row.locator(`[data-chip-type="source"][data-room="${ROOM}"]`)).toBeVisible();
  await expect(row).toHaveAttribute('data-conversation-id', conversationId);

  await open(page, `/dock/conversation/${conversationId}`);
  await expect(page.getByTestId('room-chip')).toContainText(ROOM);
  await page.getByTestId('room-chip').click();
  await page.getByTestId(`room-attach-${projectId}`).click();
  await expect(page.getByTestId('participants-line').getByTestId('stakeholder-project-chip')).toHaveCount(1);
});

test('2. a person: trust first', async ({ page }) => {
  // Test 1 attaches the room through its menu; attaching it again changes nothing, so this test also runs alone.
  await graph('post', `/graph/project/${projectId}/stakeholders-attach`, { kind: 'room', ...room });
  await open(page, `/dock/conversation/${conversationId}`);
  const who = page.getByTestId('participants-line').getByTestId('participant').first();
  await who.getByTestId('participant-name').click();
  const attach = page.getByTestId(`participant-attach-${projectId}`);
  await expect(attach).toHaveAttribute('data-disabled', '');
  await expect(attach).toContainText('trust first');
  await page.getByTestId('participant-trust').click();
  await expect(attach).not.toHaveAttribute('data-disabled', '');
  await attach.click();
  await expect(page.getByTestId('participants-line').getByTestId('stakeholder-project-chip')).toHaveCount(2);
  await expect(who.getByTestId('trusted-check')).toBeVisible();

  const held = await graph<{ rooms: unknown[]; profiles: unknown[] }>('get', `/graph/project/${projectId}/stakeholders`);
  const same = (e: { channel: string; address: string }) => expect.objectContaining({ channel: e.channel, address: e.address });
  expect(held.rooms).toContainEqual(same(room!));
  expect(held.profiles).toContainEqual(same(person!));
});

test('3. the People tab', async ({ page }) => {
  await open(page, `/dock/project/${projectId}`);
  await page.getByTestId('project-home-tab-people').click();
  await page.waitForURL('**/project-people**');
  const rows = page.getByTestId('people-stakeholder');
  await expect(rows.filter({ hasText: ROOM })).toBeVisible(); // the list is drawn: only then is its count the count
  const before = await rows.count();
  expect(before).toBeGreaterThanOrEqual(2);
  await rows.filter({ hasText: ROOM }).getByTestId('people-detach').click();
  await expect(rows).toHaveCount(before - 1);
  await expect(page.getByTestId('people-detached')).toContainText(`${ROOM} detached`);
  await page.getByTestId('people-undo').click();
  await expect(rows).toHaveCount(before);

  await open(page, `/dock/project/${projectId}/project-people`);
  await expect(rows).toHaveCount(before);
});
