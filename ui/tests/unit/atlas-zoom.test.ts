import Graph from 'graphology';
import { afterEach, expect, it, vi } from 'vitest';
import { AtlasGraphRenderer } from '@src/components/graph-view/graph/AtlasGraphRenderer';

afterEach(() => vi.restoreAllMocks());

it('the wheel zooms at the cursor: the node under it stays put, the rest moves away', () => {
  const ctx = new Proxy({}, { get: () => () => undefined });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as never);
  const graph = new Graph();
  graph.mergeEdge('root', 'a');

  const host = document.createElement('div');
  Object.defineProperties(host, { clientWidth: { value: 1600 }, clientHeight: { value: 1200 } });
  // The host is not at the page's corner, so page and host coordinates differ.
  host.getBoundingClientRect = () => ({ left: 50, top: 30 }) as DOMRect;
  const atlas = new AtlasGraphRenderer(graph, 'tree');
  atlas.init(host);
  const at = (key: string) => {
    const { left, top } = host.querySelector<HTMLElement>(`[data-node-key="${key}"]`)!.style;
    return { x: parseFloat(left), y: parseFloat(top) };
  };

  const a = at('a');
  const gap = () => Math.hypot(at('root').x - at('a').x, at('root').y - at('a').y);
  const before = gap();
  host.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, clientX: a.x + 50, clientY: a.y + 30 }));

  expect(at('a').x).toBeCloseTo(a.x);
  expect(at('a').y).toBeCloseTo(a.y);
  expect(gap()).toBeGreaterThan(before);
  atlas.destroy();
});
