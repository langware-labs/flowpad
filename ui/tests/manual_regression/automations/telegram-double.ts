/** A Telegram channel whose far end is the loopback double (`tests/e2e/channel_doubles.py`): messages arrive through
 *  the real path, no account needed. One per spec; `stop` deletes its source, with the messages that came through it,
 *  and ends the double. */
import { spawn } from 'node:child_process';
import { expect, type APIRequestContext } from '@playwright/test';
import { apiOrigin, configuredFileEnv, REPO_ROOT } from '../_shared/api';
import { graphCall } from '../_shared/conversation';

export type Graph = <T = Record<string, unknown>>(method: 'get' | 'post' | 'delete', route: string, data?: unknown) => Promise<T>;
export type Arrived = { id: string; text: string; conversation_id: string; tags: string[] };

/** One graph route, its answer unwrapped; anything but success fails the test. */
export const graphOf = (api: APIRequestContext): Graph => (method, route, data) => graphCall(api, method, `/graph/${route}`, data);

export async function telegramDouble(api: APIRequestContext, name: string) {
  const graph = graphOf(api);
  const doubles = spawn('uv', ['run', 'python', 'tests/e2e/channel_doubles.py', '--backend', apiOrigin(), '--channels', 'telegram'], {
    cwd: REPO_ROOT, env: { ...process.env, ...configuredFileEnv(), FLOWPAD_SKIP_DOTENV: 'true' }, stdio: ['ignore', 'pipe', 'pipe'],
  });
  const control = await new Promise<string>((resolve, reject) => {
    let buffer = '', errors = '';
    doubles.stderr.on('data', (chunk) => { errors += String(chunk); });
    doubles.stdout.on('data', (chunk) => {
      buffer += String(chunk);
      const line = buffer.split('\n').find((value) => value.includes('"control"'));
      if (line) resolve(JSON.parse(line).control);
    });
    doubles.on('exit', (code) => reject(new Error(`channel fixture exited ${code}: ${errors}`)));
  });
  const entry = (await (await api.get(`${control}/channels`)).json()).telegram;
  const source = await graph<{ id: string }>('post', 'data_source', {
    name, provider: 'telegram', config: entry.config, inbound_allowed_senders: [], ...entry.fields,
    ...(entry.secret_store ? { secret_store: entry.secret_store } : {}),
  });
  await graph('post', `data_source/${source.id}/verify`, {});
  return {
    /** Answers the arrived messages, in the same order. */
    async deliver(messages: Array<{ sender: string; text: string }>): Promise<Arrived[]> {
      for (const data of messages)
        expect((await api.post(`${control}/deliver`, { data: { channel: 'telegram', ...data } })).ok()).toBe(true);
      await graph('post', `data_source/${source.id}/sync`, {});
      let arrived: Array<Arrived | undefined> = [];
      await expect.poll(async () => {
        const rows = await graph<Arrived[]>('get', 'flow_message');
        arrived = messages.map(({ text }) => rows.find((row) => row.text === text && row.conversation_id));
        return arrived.every(Boolean);
      }).toBe(true);
      return arrived as Arrived[];
    },
    async stop() {
      // The instance is shared: a source left on it is one more channel in every later spec's Stream Inbox.
      try {
        await graph('delete', `data_source/${source.id}`);
      } finally {
        // Caught, so that it neither replaces a failed delete nor keeps the process from being killed.
        await api.post(`${control}/shutdown`).catch(() => undefined);
        if (doubles.exitCode === null) doubles.kill('SIGTERM');
      }
    },
  };
}
