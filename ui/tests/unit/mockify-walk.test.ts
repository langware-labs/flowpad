/** The mockify walker (skill asset `mock-tree.js`): one position in the list of nodes, moved only by a call. */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInNewContext } from 'node:vm';
import { afterEach, describe, expect, it, vi } from 'vitest';

const SOURCE = readFileSync(
  resolve(__dirname, '../../../flow_sdk/system_projects/flowpad_assistant/.claude/skills/mockify/assets/mock-tree.js'),
  'utf8',
);

type Button = { id: string; opens?: string };
type Screen = { id: string; buttons: Button[] };
type Node = { id: string; screen: string; highlight: string | null };

function load(screens: Screen[], nodes: Node[]) {
  const window: { MOCKIFY: unknown; mock?: any } = { MOCKIFY: { tree: { screens, nodes } } };
  runInNewContext(SOURCE, { window, setTimeout, setInterval });
  return window.mock;
}

const SCREENS: Screen[] = [
  { id: 'home', buttons: [{ id: 'try', opens: 'try' }, { id: 'gear', opens: 'settings' }, { id: 'dead' }] },
  { id: 'try', buttons: [{ id: 'close', opens: 'home' }] },
  { id: 'settings', buttons: [{ id: 'back', opens: 'home' }] },
];
const NODES: Node[] = [
  { id: 'home-try', screen: 'home', highlight: 'try' },
  { id: 'try-1', screen: 'try', highlight: null },
  { id: 'home-gear', screen: 'home', highlight: 'gear' },
  { id: 'settings-1', screen: 'settings', highlight: null },
];
const small = () => load(SCREENS, NODES);

afterEach(() => vi.useRealTimers());

describe('mockify walk', () => {
  it('next and back move exactly one node and stop at the ends', () => {
    const mock = small();
    const seen = [mock.current.id];
    while (mock.next()) seen.push(mock.current.id);
    expect(seen).toEqual(NODES.map((n) => n.id));
    expect([mock.canNext, mock.next(), mock.current.id]).toEqual([false, false, 'settings-1']);
    while (mock.back()) seen.pop();
    expect([seen.length, mock.canBack, mock.back(), mock.index]).toEqual([1, false, false, 0]);
  });

  it('reset goes to the first node; go takes a node id and refuses anything else', () => {
    const mock = small();
    expect([mock.go('home-gear'), mock.index, mock.go('home'), mock.index]).toEqual([true, 2, false, 2]);
    expect([mock.reset(), mock.index]).toEqual([true, 0]);
  });

  it.each([
    ['the highlighted button goes to the next node', 'home-try', 'try', 'try-1'],
    ['the same screen again: its other button is now the way on', 'home-gear', 'gear', 'settings-1'],
    ['a button another node highlights goes where that node leads', 'home-try', 'gear', 'settings-1'],
    ['and backwards too', 'home-gear', 'try', 'try-1'],
    ['a button no node highlights opens the first node of its screen', 'settings-1', 'back', 'home-try'],
  ])('click: %s', (_what, from, button, lands) => {
    const mock = small();
    mock.go(from);
    expect(mock.target(button).id).toBe(lands);
    expect([mock.click(button), mock.current.id]).toEqual([true, lands]);
  });

  it.each(['dead', 'ghost', 'close'])('click: %s is not part of the mock here, so nothing moves', (button) => {
    const mock = small();
    const heard = vi.fn();
    mock.onChange(heard);
    expect([mock.target(button), mock.click(button), mock.index, heard.mock.calls.length]).toEqual([null, false, 0, 0]);
  });

  it('nothing moves without a call: an hour passes on every node and it stays', () => {
    vi.useFakeTimers();
    const mock = small();
    const heard = vi.fn();
    mock.onChange(heard);
    for (let k = 0; k < NODES.length; k++) {
      expect(vi.getTimerCount()).toBe(0);
      vi.advanceTimersByTime(3_600_000);
      expect(mock.index).toBe(k);
      mock.next();
    }
    expect(heard).toHaveBeenCalledTimes(NODES.length - 1);
  });

  it('200 random mocks: every node is walked once each way and every highlight opens the next one', () => {
    let seed = 7;
    const rnd = (n: number) => (seed = (seed * 48271) % 2147483647) % n;
    for (let round = 0; round < 200; round++) {
      const shown = Array.from({ length: 2 + rnd(30) }, () => `s${rnd(8)}`);
      const screens = [...new Set(shown)].map((id) => ({
        id,
        buttons: [...new Set(shown)].map((to) => ({ id: `b-${to}`, opens: to })),
      }));
      const nodes = shown.map((screen, k) => ({
        id: `n${k}`,
        screen,
        highlight: k + 1 < shown.length && rnd(4) ? `b-${shown[k + 1]}` : null,
      }));
      const mock = load(screens, nodes);
      nodes.forEach((node, k) => {
        expect(mock.index).toBe(k);
        if (node.highlight) expect(mock.target(node.highlight)).toBe(mock.nodes[k + 1]);
        // every button of every screen leads to a node that shows what it opens
        for (const b of mock.screenOf(node).buttons) expect(mock.target(b.id).screen).toBe(b.opens);
        expect(mock.next()).toBe(k + 1 < nodes.length);
      });
      for (let k = nodes.length - 1; k > 0; k--) expect([mock.index, mock.back()]).toEqual([k, true]);
    }
  });
});
