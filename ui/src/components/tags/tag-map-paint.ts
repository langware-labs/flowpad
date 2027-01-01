import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { iconDataUri } from '@src/components/graph-view/icons/iconToDataUri';
import { lucideByName } from '@src/lib/lucide-by-name';
import { itemCount, leaf } from './tag-browser-model';
import { tagColors } from './tag-browser-colors';
import { visibleTags, type MapNode, type TagMapLayout } from './tag-map-layout';

export type Camera = {
  x: number;
  y: number;
  sx: number;
  sy: number;
  width: number;
  height: number;
  split: number;
  tail: number;
};
export type Label = { node: MapNode; x: number; y: number; w: number; h: number };

// One very deep path must not shrink the first few columns to a thread.
// The slope changes only between columns, so edges stay ordinary cubics.
function stretch(x: number, split: number, ratio: number) {
  return x + Math.sign(x) * Math.max(0, Math.abs(x) - split) * (ratio - 1);
}
export const screenX = (v: Camera, x: number) => v.x + v.sx * stretch(x, v.split, v.tail);
export const worldX = (v: Camera, x: number) => stretch((x - v.x) / v.sx, v.split, 1 / v.tail);

export function mapPalette(canvas: HTMLCanvasElement, repaint: () => void) {
  const css = getComputedStyle(canvas);
  const color = (key: string) => css.getPropertyValue('--tb-' + key).trim();
  const colors = tagColors.map(color);
  // Only rasterize colours and badges that appear in visible labels.
  const icons = new Map<string, HTMLImageElement>();
  const TagIcon = iconForType('tag');
  const ink = color('ink');
  function glyph(tint: string, badge?: string) {
    const key = badge ?? tint;
    let image = icons.get(key);
    if (!image) {
      image = new Image();
      image.onload = repaint;
      image.src = badge ? iconDataUri(lucideByName(badge), ink) : iconDataUri(TagIcon, tint);
      icons.set(key, image);
    }
    return image;
  }
  function dispose() {
    for (const image of icons.values()) image.onload = null;
  }
  return { colors, dispose, glyph, ink, muted: color('muted'), paper: color('paper'), font: css.fontFamily };
}

/** Draw in screen coordinates so the fit can compress tall trees without distorting the lettering. */
export function paintTags(
  ctx: CanvasRenderingContext2D,
  layout: TagMapLayout,
  camera: Camera,
  palette: ReturnType<typeof mapPalette>,
  type: string,
  title: string,
  counts: string,
  focus?: MapNode,
  streamInboxSearch?: string,
): Label[] {
  const { x, y, sx, sy, width, height } = camera;
  const scale = Math.abs(sx);
  const { ink, muted, paper, colors, font } = palette;
  const { nodes, edges } = visibleTags(
    layout,
    {
      left: worldX(camera, sx > 0 ? 0 : width),
      right: worldX(camera, sx > 0 ? width : 0),
      top: -y / sy,
      bottom: (height - y) / sy,
    },
    3 / sy,
  );
  ctx.clearRect(0, 0, width, height);
  ctx.lineCap = 'round';
  ctx.textBaseline = 'middle';

  const path = new Map<number, MapNode>();
  for (let n = focus; n?.parent; n = n.parent) path.set(n.depth * n.side, n);
  const tintOf = (n: MapNode) => n.tag.color ?? colors[n.colorIndex];
  const pathNode = (n: MapNode) => path.get(n.depth * n.side);
  const streamInbox = streamInboxSearch !== undefined;
  const dim = (n: MapNode) =>
    streamInbox ? !n.tag.search.includes(streamInboxSearch) : type && type !== 'tag' && !itemCount(n.tag, type);
  const outside = (n: MapNode) => !streamInbox && focus && !n.tag.name.startsWith(focus.tag.name + '.');
  function connect(n: MapNode, active: boolean) {
    const parent = n.parent!;
    const start = screenX(camera, parent.x + (n.side * parent.width) / 2);
    const end = screenX(camera, n.x - (n.side * n.width) / 2);
    const mid = (start + end) / 2;
    const from = y + parent.y * sy,
      to = y + n.y * sy;
    ctx.beginPath();
    ctx.moveTo(start, from);
    ctx.bezierCurveTo(mid, from, mid, to, end, to);
    ctx.strokeStyle = tintOf(n);
    ctx.lineWidth = active ? 2.6 : n.depth === 1 ? 2 : 1.25;
    ctx.globalAlpha = active ? 1 : dim(n) || outside(n) ? 0.15 : n.depth === 1 ? 0.96 : 0.68;
    ctx.stroke();
  }
  for (const n of edges) if (pathNode(n) !== n) connect(n, false);
  // Keep the selected path intact, even when the overview samples dense rows.
  for (const n of path.values()) connect(n, true);

  const labels: Label[] = [];
  const focusLeaf = focus && leaf(focus.tag.name);
  function labelBox(n: MapNode): Label {
    const w = n.width * scale * (Math.abs(n.x) > camera.split ? camera.tail : 1);
    const h = Math.max(n.depth === 1 ? 20 : 16, n.height * Math.min(scale, sy));
    return { node: n, x: screenX(camera, n.x), y: y + n.y * sy, w, h };
  }
  let lastX = NaN,
    lastY = -Infinity;
  for (const n of nodes) {
    if (!n.depth || pathNode(n) === n) continue;
    const box = labelBox(n);
    const { x: cx, y: cy, h, w } = box;
    const ancestor = pathNode(n);
    if (n.x !== lastX) lastY = -Infinity;
    lastX = n.x;
    const compact = w < 50 || cy - lastY < h - 0.1 || (ancestor && Math.abs(n.y - ancestor.y) * sy < h);
    if (compact) {
      ctx.fillStyle = tintOf(n);
      ctx.globalAlpha = dim(n) || outside(n) ? 0.14 : 0.62;
      // A compact intermediate node still has to bridge the gap to its children.
      if (n.tag.children.length) {
        ctx.globalAlpha *= w < 50 ? 1 : 0.22;
        ctx.fillRect(cx - w / 2, cy - 0.5, w, 1);
      }
      ctx.beginPath();
      ctx.arc(cx - (n.side * Math.sign(sx) * w) / 2, cy, 1.7, 0, 2 * Math.PI);
      ctx.fill();
    } else {
      lastY = cy;
      labels.push(box);
    }
  }
  for (const n of path.values()) {
    const box = labelBox(n);
    if (box.w > 45) labels.push(box);
  }

  const peer = (n: MapNode) => (streamInbox ? focus === n : focusLeaf === leaf(n.tag.name));
  if (focus && !streamInbox) {
    const end = (n: MapNode) => screenX(camera, n.x + (n.side * n.width) / 2);
    const start = end(focus),
      from = y + focus.y * sy;
    ctx.setLineDash([4, 5]);
    ctx.globalAlpha = 0.72;
    ctx.strokeStyle = tintOf(focus);
    ctx.lineWidth = 1.3;
    for (const { node: n, y: to } of labels) {
      if (n === focus || !peer(n)) continue;
      ctx.beginPath();
      ctx.moveTo(start, from);
      if (n.side === focus.side) {
        const outer = start + Math.sign(sx) * n.side * 25;
        ctx.bezierCurveTo(outer, from, outer, to, end(n), to);
      } else {
        const rim = from + to < height ? 4 : height - 4;
        const left = start < end(n) ? 4 : width - 4;
        ctx.lineTo(left, from);
        ctx.lineTo(left, rim);
        ctx.lineTo(width - left, rim);
        ctx.lineTo(width - left, to);
        ctx.lineTo(end(n), to);
      }
      ctx.stroke();
    }
    ctx.setLineDash([]);
  }
  for (const { node: n, x: cx, y: cy, w, h } of labels) {
    const main = n.depth === 1,
      selected = peer(n),
      strong = pathNode(n) === n;
    const tint = tintOf(n),
      side = (streamInbox ? 1 : n.side) * Math.sign(sx);
    const size = Math.max(0.65, Math.min(w / n.width, h / (main ? 25 : 17)));
    const highlight = !streamInbox && (selected || strong);
    const opacity = highlight ? 1 : dim(n) ? 0.3 : outside(n) ? 0.48 : 1;
    if (main || selected || strong) {
      ctx.beginPath();
      ctx.roundRect(cx - w / 2, cy - h / 2, w, h, 10 * size);
      ctx.globalAlpha = 1;
      ctx.fillStyle = paper;
      ctx.fill();
      ctx.fillStyle = tint;
      ctx.globalAlpha = opacity * (selected ? 0.22 : strong ? 0.12 : 0.08);
      ctx.fill();
      if (main || selected) {
        ctx.globalAlpha = opacity * (selected ? 1 : 0.54);
        ctx.strokeStyle = tint;
        ctx.lineWidth = selected ? 1.55 : 1;
        ctx.stroke();
      }
    }
    ctx.globalAlpha = opacity;
    const pad = (main && w > 76 ? 9 : 4) * size;
    const start = cx - side * (w / 2 - pad);
    const glyph = (n.depth < 3 || n.tag.iconKey) && w > 76 ? palette.glyph(tint) : null;
    const iconSize = (glyph ? 16 : 6) * size;
    if (glyph?.naturalWidth) {
      const left = start + Math.min(0, side) * iconSize;
      ctx.drawImage(glyph, left, cy - iconSize / 2, iconSize, iconSize);
      if (n.tag.iconKey) {
        const badge = palette.glyph(tint, n.tag.iconKey);
        if (badge.naturalWidth) {
          ctx.fillStyle = paper;
          ctx.beginPath();
          ctx.arc(left + 14 * size, cy + 5 * size, 6 * size, 0, 2 * Math.PI);
          ctx.fill();
          ctx.drawImage(badge, left + 9 * size, cy, 10 * size, 10 * size);
        }
      }
    } else {
      ctx.fillStyle = tint;
      ctx.beginPath();
      ctx.arc(start + (side * iconSize) / 2, cy, 2.8 * size, 0, 2 * Math.PI);
      ctx.fill();
    }
    let room = w - pad * 2 - iconSize - 5 * size;
    if (room > 84 * size) {
      ctx.font = '500 ' + Math.max(10, 11.5 * size) + 'px ' + font;
      ctx.fillStyle = selected ? tint : muted;
      ctx.textAlign = side > 0 ? 'right' : 'left';
      const count = itemCount(n.tag, type).toLocaleString();
      ctx.fillText(count, cx + side * (w / 2 - pad), cy);
      room -= ctx.measureText(count).width + 6 * size;
    }
    const fontSize = streamInbox ? (main ? 14 : 12) : main ? 16.5 : n.depth === 2 ? 14 : 13;
    ctx.font = (main ? '650 ' : '550 ') + Math.max(10.5, fontSize * size) + 'px ' + font;
    ctx.fillStyle = ink;
    ctx.textAlign = side > 0 ? 'left' : 'right';
    const label = n.tag.label;
    const textWidth = ctx.measureText(label).width;
    const clipped =
      textWidth > room * 1.1
        ? label.slice(0, Math.max(1, Math.floor((label.length * room) / textWidth) - 1)) + '…'
        : label;
    ctx.fillText(clipped, start + side * (iconSize + 5 * size), cy, Math.max(1, room));
  }
  ctx.globalAlpha = 1;
  const half = (layout.root.width * scale) / 2;
  ctx.textAlign = 'center';
  ctx.fillStyle = ink;
  ctx.font = '700 ' + Math.max(12, (streamInbox ? 21 : 30) * scale) + 'px ' + font;
  ctx.fillText(title, x, y - Math.max(6, 9 * scale), half * 1.75);
  ctx.fillStyle = muted;
  ctx.font = '550 ' + Math.max(10, 12.5 * scale) + 'px ' + font;
  ctx.fillText(counts, x, y + Math.max(8, 16 * scale), half * 1.75);
  for (const side of [-1, 1]) {
    const gradient = ctx.createLinearGradient(0, y - 20 * scale, 0, y + 20 * scale);
    for (let i = 0; i < 4; i++) gradient.addColorStop(i / 3, colors[(side < 0 ? 0 : 5) + i]);
    ctx.fillStyle = gradient;
    ctx.beginPath();
    ctx.roundRect(x + side * half - 3.5 * scale, y - 20 * scale, 7 * scale, 40 * scale, 4 * scale);
    ctx.fill();
  }
  return labels;
}
