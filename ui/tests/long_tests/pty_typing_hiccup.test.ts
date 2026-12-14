/**
 * PTY typing hiccup — fast typing into a live shell, char by char, for 5 s.
 *
 * Reproduces "I type fast in the browser terminal and every so often it hangs 1-3 s".
 * Each keystroke goes out the way xterm's onData does it: one terminal-command/input
 * over the WS per char, fire-and-forget (onData never waits for the previous one).
 * The PTY runs `cat > /dev/null`, so the only output is the tty echo: the k-th echoed
 * printable char IS the k-th typed char, and its arrival time is that key's latency.
 *
 * While it types, another tab lists the markdown files of this repo (the Markdown
 * menu's folder tree, /assets/markdown-files): a walk that ran on the event loop held
 * every keystroke behind it for 1-3 s.
 *
 * Reported per key: send→ack (request path) and send→echo (what the user sees).
 * Fails when any key's echo takes longer than HICCUP_MS.
 *
 * Requires a running backend (see RUN.md).
 */
import { apiClient, ComputeNode, ConnectionManager, GRAPH_API_PREFIX } from '@sdk';
import { v4 as uuidv4 } from 'uuid';
import * as path from 'path';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiTestSetup, get_local_compute_node, getTestSignupInfo } from '../utils/test-utils';

const DURATION_MS = 5000;
const KEY_INTERVAL_MS = 25; // ~40 keys/s, a fast typist
const HICCUP_MS = 500;
const WORDS = 'the quick brown fox jumps over lazy dog while typing fast into terminal'.split(' ');

const REPO_ROOT = path.resolve(__dirname, '../../..');

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function decode(b64: string): string {
  const s = atob(b64);
  const bytes = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) bytes[i] = s.charCodeAt(i);
  return new TextDecoder().decode(bytes);
}

function send(manager: ConnectionManager, cnId: string, shellId: string, data: string) {
  return manager.sendRestApiMessage({
    message_type: 'rest_api_msg',
    message_id: uuidv4(),
    method: 'POST',
    scope: [],
    direct_resource_type: null,
    target_typeid: { type: 'compute_node', id: cnId },
    action: 'terminal-command',
    sub_path: 'input',
    query_params: null,
    body: { shell_id: shellId, data },
  });
}

function pct(xs: number[], p: number): number {
  const s = [...xs].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))] ?? 0;
}

describe('pty typing hiccup', () => {
  let cn: ComputeNode;
  let manager: ConnectionManager;

  beforeEach(async (ctx: any) => {
    await apiTestSetup(getTestSignupInfo(), ctx.task.name);
    cn = await get_local_compute_node('pty-typing-node');
    await cn.setup();
    manager = ConnectionManager.getInstance();
    await vi.waitFor(() => expect(manager.connected).toBe(true), { timeout: 5000, interval: 100 });
  });

  it(`typing char by char for ${DURATION_MS / 1000}s never stalls an echo > ${HICCUP_MS}ms`, async () => {
    const shellId = ((await apiClient.post<any>(`${GRAPH_API_PREFIX}/shell`, {
      name: 'typing-hiccup',
      compute_node_id: cn.id,
    })) as any).id as string;

    let out = '';
    const onOut = (msg: { shell_id: string; data: string }) => {
      if (msg.shell_id === shellId) out += decode(msg.data);
    };
    manager.on('on_pty_output_msg', onOut);

    await apiClient.post(`${GRAPH_API_PREFIX}/${ComputeNode.type}/${cn.id}/terminal-command/start`, {
      shell_id: shellId,
      connection_id: manager.id,
      rows: 24,
      cols: 80,
    });

    // Enter a quiet echo-only sink and wait until it is ready.
    const READY = `READY_${Date.now()}`;
    await send(manager, cn.id, shellId, `echo ${READY}; cat > /dev/null\r`);
    await vi.waitFor(() => expect(out.split(READY).length).toBeGreaterThanOrEqual(3), {
      timeout: 15000,
      interval: 20,
    });
    await sleep(300);

    // Echoed printable chars arrive after this point; count them in order.
    const base = out.length;
    const echoAt: number[] = [];
    let seen = 0;
    const tracker = (msg: { shell_id: string }) => {
      if (msg.shell_id !== shellId) return;
      const now = performance.now();
      const printable = out.slice(base).replace(/[\r\n]/g, '').length;
      while (seen < printable) echoAt[seen++] = now;
    };
    manager.on('on_pty_output_msg', tracker);

    let typing = true;
    const treeWalks = (async () => {
      while (typing) await apiClient.get(`/api/v1/assets/markdown-files?root=${encodeURIComponent(REPO_ROOT)}`);
    })();

    const sentAt: number[] = [];
    const ackAt: number[] = [];
    const t0 = performance.now();
    let w = 0;
    while (performance.now() - t0 < DURATION_MS) {
      const word = WORDS[w++ % WORDS.length] + ' ';
      for (const ch of word) {
        const i = sentAt.length;
        sentAt[i] = performance.now();
        void send(manager, cn.id, shellId, ch).then(() => (ackAt[i] = performance.now()));
        await sleep(KEY_INTERVAL_MS);
      }
      if (w % 4 === 0) await send(manager, cn.id, shellId, '\r'); // a line now and then
    }
    typing = false;
    await treeWalks;
    await vi.waitFor(() => expect(seen).toBeGreaterThanOrEqual(sentAt.length), { timeout: 10000, interval: 20 })
      .catch(() => {});
    manager.off('on_pty_output_msg', tracker);
    manager.off('on_pty_output_msg', onOut);
    await send(manager, cn.id, shellId, '\x03');

    const echo = sentAt.map((s, i) => (echoAt[i] ?? Infinity) - s);
    const ack = sentAt.map((s, i) => (ackAt[i] ?? Infinity) - s);
    const stalls = echo
      .map((ms, i) => ({ i, ms: Math.round(ms), atMs: Math.round(sentAt[i] - t0), ackMs: Math.round(ack[i]) }))
      .filter((s) => s.ms > HICCUP_MS);
    console.log(
      `[typing] keys=${sentAt.length} echoed=${seen} ` +
        `echo p50=${pct(echo, 50).toFixed(0)} p99=${pct(echo, 99).toFixed(0)} max=${Math.max(...echo).toFixed(0)}ms ` +
        `ack p50=${pct(ack, 50).toFixed(0)} p99=${pct(ack, 99).toFixed(0)} max=${Math.max(...ack).toFixed(0)}ms`,
    );
    if (stalls.length) console.log('[typing] stalls (key, echo ms, sent at ms, ack ms):', stalls.slice(0, 20));

    expect(seen, 'every typed key echoes back').toBe(sentAt.length);
    expect(stalls, `no key waits > ${HICCUP_MS}ms for its echo`).toEqual([]);
  }, 30000);
});
