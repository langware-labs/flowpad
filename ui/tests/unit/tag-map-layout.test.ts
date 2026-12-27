import { describe, expect, it } from 'vitest';
import { indexTags } from '@src/components/tags/tag-browser-model';
import { hitTag, layoutTags, visibleTags } from '@src/components/tags/tag-map-layout';

const tag = (id: string) => ({ type: 'tag', id });
function tree(names: string[]) {
  return indexTags({
    nodes: names.map(tag),
    edges: names
      .filter((n) => n.includes('.'))
      .map((n) => ({
        kind: 'child',
        from: tag(n.slice(0, n.lastIndexOf('.'))),
        to: tag(n),
      })),
  });
}

describe('all-tags map', () => {
  const names = ['a', 'a.mail', 'b', 'z', 'z.mail', 'z.mail.open', 'z.mail.open.file', 'z.one', 'z.two', 'z.three'];
  const index = tree(names);
  const map = layoutTags(index, 'name');
  const node = (name: string) => map.byName.get(name)!;

  it('keeps the dominant branch together and respects the browser sort', () => {
    expect(layoutTags(index, 'name')).toBe(map);
    expect(layoutTags(index, 'items').byName.get('z')!.side).toBe(-1);
    expect(node('z').side).toBe(1);
    expect(node('a').side).toBe(node('b').side);
    expect(node('a.mail').parent).toBe(node('a'));
    expect(node('z.mail').parent).toBe(node('z'));
    expect(node('z.mail.open.file').colorIndex).toBe(node('z').colorIndex);
    const reversed = layoutTags(tree([...names].reverse()), 'name');
    for (const { tag, x, y } of map.byName.values()) {
      expect(reversed.byName.get(tag.name)).toMatchObject({ x, y });
    }
  });

  it('fits and picks every tag including repeated names without overlapping', () => {
    const { nodes, edges } = visibleTags(map, map.bounds);
    expect(nodes.map((n) => n.tag.name).sort()).toEqual(['', ...names].sort());
    expect(edges).toHaveLength(names.length);
    const { left, top, right, bottom } = map.bounds;
    for (const n of nodes) {
      expect(hitTag(map, n.x, n.y)).toBe(n);
      expect(n.x - n.width / 2 >= left && n.x + n.width / 2 <= right).toBe(true);
      expect(n.y - n.height / 2 >= top && n.y + n.height / 2 <= bottom).toBe(true);
      for (const m of nodes) {
        if (n === m || Math.abs(n.x - m.x) >= (n.width + m.width) / 2) continue;
        expect(Math.abs(n.y - m.y)).toBeGreaterThan((n.height + m.height) / 2);
      }
    }
    expect(hitTag(map, 0, map.root.height)).toBeUndefined();
  });

  it('retains just the curve crossing a narrow viewport between offscreen endpoints on either side', () => {
    for (const child of [node('b'), node('z.two')]) {
      const parent = child.parent!;
      const x = (parent.x + child.x + (child.side * (parent.width - child.width)) / 2) / 2;
      const y = (parent.y + child.y) / 2;
      const box = { left: x - 1, right: x + 1, top: y - 1, bottom: y + 1 };
      expect(visibleTags(map, box)).toEqual({ nodes: [], edges: [child] });
      expect(hitTag(map, x, y)).toBeUndefined();
    }
  });

  it('samples dense columns and their edges at low zoom without dropping tags from the index', () => {
    const dense = layoutTags(tree(['a', ...Array.from({ length: 100 }, (_, i) => `a.t${i}`)]), 'name');
    const { nodes, edges } = visibleTags(dense, dense.bounds, 300);
    expect(nodes.length).toBeLessThanOrEqual(12);
    expect(edges).toEqual(nodes.slice(1));
    expect(visibleTags(dense, dense.bounds).nodes).toHaveLength(102);
  });
});
