import { tagList, type TagBranch, type TagIndex } from './tag-browser-model';
import { paletteIndex, tagColors } from './tag-browser-colors';

export type MapRect = { left: number; top: number; right: number; bottom: number };
export type MapNode = {
  tag: TagBranch;
  x: number;
  y: number;
  width: number;
  height: number;
  side: -1 | 0 | 1;
  depth: number;
  colorIndex: number;
  parent: MapNode | null;
};
export type TagMapLayout = {
  root: MapNode;
  byName: Map<string, MapNode>;
  bounds: MapRect;
  columns: MapNode[][];
};

const sizes = [
  { width: 174, height: 64, gap: 0 },
  { width: 166, height: 36, gap: 76 },
  { width: 138, height: 27, gap: 58 },
  { width: 132, height: 20, gap: 48 },
];
const size = (depth: number) => sizes[Math.min(depth, sizes.length - 1)];
const cache = new WeakMap<TagIndex, Map<string, TagMapLayout>>();

type Branch = { tag: TagBranch; span: number; children: Branch[] };
const branchGap = 10;
const childGap = 2;
const span = (branches: Branch[], gap: number) => branches.reduce((h, b) => h + b.span + gap, -gap);

/** Reserve a vertical band for each subtree, then center parents within their bands. */
export function layoutTags(index: TagIndex, sort: string): TagMapLayout {
  const layouts = cache.get(index) ?? new Map<string, TagMapLayout>();
  const cached = layouts.get(sort);
  if (cached) return cached;

  function measure(tag: TagBranch, depth: number): Branch {
    const children = tag.children.length ? tagList(tag, '', sort).map((child) => measure(child, depth + 1)) : [];
    return { tag, children, span: Math.max(size(depth).height, span(children, childGap)) };
  }

  const { width, height } = size(0);
  const root: MapNode = {
    tag: index.tags.get('')!,
    parent: null,
    depth: 0,
    side: 0,
    x: 0,
    y: 0,
    width,
    height,
    colorIndex: 0,
  };
  const byName = new Map([['', root]]);
  const bounds = { left: -width / 2, right: width / 2, top: -height / 2, bottom: height / 2 };
  const columns = [[root]];
  const branches = tagList(root.tag, '', sort).map((tag) => measure(tag, 1));
  const branchColor = (i: number) =>
    branches.length > tagColors.length ? i % tagColors.length : paletteIndex(i, branches.length);

  // Keep the browser's order and split at the branch boundary nearest the midpoint.
  const halfway = span(branches, branchGap) / 2;
  let split = 0;
  let top = 0;
  while (split < branches.length && top + branches[split].span / 2 < halfway) {
    top += branches[split++].span + branchGap;
  }

  function placeSide(side: -1 | 1, group: Branch[], offset: number) {
    const levels: MapNode[][] = [];
    function place(parent: MapNode, siblings: Branch[]) {
      const depth = parent.depth + 1;
      const { width, height, gap } = size(depth);
      const x = parent.x + side * (parent.width / 2 + gap + width / 2);
      const spacing = depth === 1 ? branchGap : childGap;
      let y = parent.y - span(siblings, spacing) / 2;
      for (const branch of siblings) {
        const colorIndex = depth === 1 ? branchColor(offset++) : parent.colorIndex;
        const node = { tag: branch.tag, parent, depth, side, x, y: y + branch.span / 2, width, height, colorIndex };
        byName.set(node.tag.name, node);
        (levels[depth - 1] ??= []).push(node);
        bounds.left = Math.min(bounds.left, x - width / 2);
        bounds.right = Math.max(bounds.right, x + width / 2);
        bounds.top = Math.min(bounds.top, node.y - height / 2);
        bounds.bottom = Math.max(bounds.bottom, node.y + height / 2);
        if (branch.children.length) place(node, branch.children);
        y += branch.span + spacing;
      }
    }
    place(root, group);
    columns.push(...levels);
  }
  placeSide(-1, branches.slice(0, split), 0);
  placeSide(1, branches.slice(split), split);
  const layout = { root, byName, bounds, columns };
  layouts.set(sort, layout);
  cache.set(index, layouts);
  return layout;
}

// Each column is sorted by y, as are its parents. At any x in the gap the curves
// keep that order, so we can binary search even when neither endpoint is on screen.
function lowerBound(column: MapNode[], y: number, value: (node: MapNode) => number, lo = 0) {
  let hi = column.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (value(column[mid]) < y) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

const center = (node: MapNode) => node.y;

export function hitTag(layout: TagMapLayout, x: number, y: number): MapNode | undefined {
  for (const column of layout.columns) {
    const first = column[0];
    if (Math.abs(x - first.x) > first.width / 2) continue;
    const node = column[lowerBound(column, y - first.height / 2, center)];
    return node && node.y <= y + first.height / 2 ? node : undefined;
  }
}

// Invert the midpoint-control cubic x(t) = (t - 1/2)^3 + 3/4 (t - 1/2) + 1/2.
// This is computed twice per visible gap, independent of the number of edges.
function curveWeight(x: number) {
  if (x <= 0 || x >= 1) return x <= 0 ? 0 : 1;
  const t = 0.5 + Math.sinh(Math.asinh(4 * x - 2) / 3);
  return t * t * (3 - 2 * t);
}

export function visibleTags(layout: TagMapLayout, box: MapRect, minStep = 0) {
  const nodes: MapNode[] = [];
  const edges: MapNode[] = [];
  for (const column of layout.columns) {
    const { x, width, height, side, parent } = column[0];
    if (x + width / 2 >= box.left && x - width / 2 <= box.right) {
      let i = lowerBound(column, box.top - height / 2, center);
      while (i < column.length && column[i].y <= box.bottom + height / 2) {
        const node = column[i++];
        nodes.push(node);
        if (minStep > height) i = lowerBound(column, node.y + minStep, center, i);
      }
    }
    if (!parent) continue;
    const start = parent.x + (side * parent.width) / 2;
    const end = x - (side * width) / 2;
    if (Math.max(start, end) < box.left || Math.min(start, end) > box.right) continue;
    const near = curveWeight(((side > 0 ? box.left : box.right) - start) / (end - start));
    const far = curveWeight(((side > 0 ? box.right : box.left) - start) / (end - start));
    const at = (n: MapNode, t: number) => n.parent!.y + t * (n.y - n.parent!.y);
    const farY = (n: MapNode) => at(n, far);
    let i = lowerBound(column, box.top, (n) => Math.max(at(n, near), farY(n)));
    while (i < column.length && Math.min(at(column[i], near), farY(column[i])) <= box.bottom) {
      const node = column[i++];
      edges.push(node);
      if (minStep > height * far) i = lowerBound(column, farY(node) + minStep, farY, i);
    }
  }
  return { nodes, edges };
}
