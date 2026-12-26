import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Maximize, Minus, Plus } from 'lucide-react';
import { useLocation } from 'react-router';
import { useHistoryNav } from '@src/navigation/use-history-nav';
import { TagCard } from './TagCard';
import { itemCount, leaf, searchKey, type TagIndex } from './tag-browser-model';
import { StreamInboxSearch, number, PathBar, type OpenTag } from './tag-browser-parts';
import { hitTag, layoutTags, type MapNode, type TagMapLayout } from './tag-map-layout';
import { mapPalette, paintTags, screenX, worldX, type Camera, type Label } from './tag-map-paint';
import './TagMap.css';

type HoverCard = { name: string; style: CSSProperties };

type MapProps = {
  index: TagIndex;
  name: string;
  type: string;
  sort: string;
  open: OpenTag;
  openTag: (name: string) => void;
  streamInbox?: {
    query: string;
    onQuery: (query: string) => void;
    onSaved: (name: string) => void;
    onEditing: (editing: boolean) => void;
  };
};

export function TagMap({ index, name, type, sort, open, openTag, streamInbox }: MapProps) {
  const { t, i18n } = useLingui();
  const history = useHistoryNav();
  const { key: entry } = useLocation();
  const layout = layoutTags(index, sort);
  const canvas = useRef<HTMLCanvasElement>(null);
  const zoom = useRef<HTMLOutputElement>(null);
  const tip = useRef<HTMLDivElement>(null);
  const map = useRef<ReturnType<typeof mountMap> | null>(null);
  const [card, setCard] = useState<HoverCard | null>(null);
  const hovered = card && index.tags.get(card.name);
  const all = streamInbox ? layout.root.tag.label : t`All tags`;
  const count = (node: MapNode) => {
    const n = itemCount(node.tag, type);
    if (streamInbox) return n === 1 ? t`1 message` : t`${number(n)} messages`;
    return type === 'tag' ? t`${number(n)} subtags` : n === 1 ? t`1 item` : t`${number(n)} items`;
  };
  const total = number(index.tags.size - 1);
  const counts = t`${total} tags` + (streamInbox || type === 'tag' ? '' : ' · ' + count(layout.root));
  const selected = name && layout.byName.get(name);
  const peers = selected ? (index.peers.get(leaf(name)) ?? []) : [];

  useLayoutEffect(() => {
    const mounted = mountMap(canvas.current!, zoom.current!, tip.current!, setCard);
    map.current = mounted;
    return () => mounted.destroy();
  }, [i18n.locale]);
  useLayoutEffect(() => {
    map.current!.update({ entry, layout, name, type, open, openTag, all, counts, count, streamInbox });
  });

  const controls = (
    <div className="tb-zoom">
      <button aria-label={t`Zoom out`} data-testid="tag-map-zoom-out" onClick={() => map.current?.scale(0.8)}>
        <Minus />
      </button>
      <output ref={zoom}>100%</output>
      <button aria-label={t`Zoom in`} data-testid="tag-map-zoom-in" onClick={() => map.current?.scale(1.25)}>
        <Plus />
      </button>
      <button
        aria-label={t`Fit all tags`}
        title={t`Fit all tags`}
        data-testid="tag-map-fit"
        onClick={() => map.current?.fit()}
      >
        <Maximize />
      </button>
    </div>
  );
  return (
    <>
      {streamInbox ? (
        <div className="tb-bar tb-stream-inbox-map-bar">
          <StreamInboxSearch query={streamInbox.query} onChange={streamInbox.onQuery} />
          <span>{counts}</span>
          {controls}
        </div>
      ) : (
        <PathBar
          name={name}
          all={all}
          label={t`Tag path`}
          open={(path) => (path ? open(path) : map.current?.fit())}
          back={() => (history.canGoBack ? history.goBack() : open(selected ? selected.tag.parent : ''))}
        >
          {controls}
        </PathBar>
      )}
      <div className="tb-canvas" data-testid="tag-map">
        <canvas ref={canvas} data-testid="tag-map-canvas" tabIndex={0} aria-label={all + ' · ' + counts} />
        <div role="tooltip" ref={tip} hidden />
        {hovered && (
          <div className="tb-floating" role="dialog" aria-label={hovered.name} style={card.style}>
            <TagCard
              key={hovered.name}
              tag={hovered}
              type={type}
              streamInbox={streamInbox && { onClose: () => map.current?.dismiss(), onSaved: streamInbox.onSaved }}
              onEditing={(value) => map.current?.setEditing(value)}
            />
          </div>
        )}
      </div>
      <footer className="tb-map-footer">
        <span role="status" title={name}>
          {streamInbox ? (
            t`Hover over a tag to edit it`
          ) : selected ? (
            <>
              <bdi>{name}</bdi> · {count(selected)}
              {peers.length > 1 && ' · ' + t`${number(peers.length)} paths`}
            </>
          ) : index.tags.size > 1 ? (
            t`Click a tag to open it`
          ) : (
            t`No tags yet. Tag an item to see it here.`
          )}
        </span>
        <span>
          {streamInbox ? (
            t`Drag to pan · Scroll to zoom`
          ) : (
            <>
              {t`Drag to pan`} &ensp; {t`Scroll to zoom`} &ensp; <kbd>Esc</kbd> {t`Reset`}
            </>
          )}
        </span>
      </footer>
    </>
  );
}

type MapState = Pick<MapProps, 'name' | 'type' | 'open' | 'openTag' | 'streamInbox'> & {
  entry: string;
  layout: TagMapLayout;
  all: string;
  counts: string;
  count: (node: MapNode) => string;
};

// Back/Forward reuse the router key. A fresh Map tab click gets a new one,
// even at the same URL. Keep only coordinates, never a canvas or tag index.
type Position = { x: number; y: number; zoom: number };
const positions = new Map<string, Position>();

const clamp = (x: number, min: number, max: number) => Math.max(min, Math.min(max, x));

/** Only selection is navigation. Camera, hit areas and hover live with this canvas. */
function mountMap(
  canvas: HTMLCanvasElement,
  output: HTMLOutputElement,
  tip: HTMLElement,
  showCard: (card: HoverCard | null) => void,
) {
  const ctx = canvas.getContext('2d')!;
  let layout: TagMapLayout;
  const direction = getComputedStyle(canvas).direction === 'rtl' ? -1 : 1;
  const view: Camera = { x: 0, y: 0, sx: 1, sy: 1, width: 0, height: 0, split: 0, tail: 1 };
  let state: MapState;
  let frame = 0,
    zoom = 1,
    fitX = 1,
    fitY = 1,
    fitTail = 1;
  let labels: Label[] = [];
  let hover: MapNode | undefined;
  let clicked: string | undefined;
  let pinned = false;
  let editing = false;
  let hoverTimer = 0;
  let pointerX = 0,
    pointerY = 0;
  let palette = mapPalette(canvas, queue);
  // next-themes applies the root class after React's layout effects. Read the
  // actual CSS change without remounting the canvas or resetting its camera.
  const theme = new MutationObserver(() => {
    palette.dispose();
    palette = mapPalette(canvas, queue);
    queue();
  });
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  function queue() {
    if (!frame)
      frame = requestAnimationFrame(() => {
        frame = 0;
        if (!view.width) return;
        const { type, name, all, counts, streamInbox } = state;
        const percent = Math.round(zoom * 100) + '%';
        if (output.value !== percent) output.value = percent;
        labels = paintTags(
          ctx,
          layout,
          view,
          palette,
          type,
          all,
          counts,
          hover || (name ? layout.byName.get(name) : undefined),
          streamInbox && searchKey(streamInbox.query),
        );
      });
  }
  function clearHover() {
    if (!hover || editing) return;
    clearTimeout(hoverTimer);
    if (tip.hidden) showCard(null);
    pinned = false;
    hover = undefined;
    tip.hidden = true;
    canvas.style.cursor = '';
  }
  function openCard(node: MapNode, pin = false) {
    clearTimeout(hoverTimer);
    hover = node;
    pinned = pin;
    tip.hidden = true;
    const width = Math.min(state.streamInbox ? 316 : 300, view.width - 8);
    const below = pointerY < view.height / 2;
    const gap = (below ? pointerY : view.height - pointerY) + 1;
    const offset = editing ? clamp(gap, 4, view.height - 300) : gap;
    showCard({
      name: node.tag.name,
      style: {
        width,
        left: clamp(pointerX - width / 2, 4, view.width - width - 4),
        [below ? 'top' : 'bottom']: offset,
        maxHeight: view.height - offset - 4,
      },
    });
    queue();
  }
  function move(x: number, y: number) {
    const { left, right, top, bottom } = layout.bounds;
    const a = screenX(view, left) - view.x,
      b = screenX(view, right) - view.x;
    view.x = clamp(x, 32 - Math.max(a, b), view.width - 32 - Math.min(a, b));
    view.y = clamp(y, 32 - view.sy * bottom, view.height - 32 - view.sy * top);
    queue();
  }
  // Bring compressed axes back to natural row spacing within a few wheel ticks.
  function setZoom(value: number) {
    const base = Math.min(fitX * fitTail, fitY);
    const rate = Math.max(1, Math.log(1 / base) / Math.log(8));
    const natural = Math.pow(1 / base, 1 / rate);
    zoom = clamp(value, 0.66, 2.5 * natural);
    const k = zoom > 1 ? Math.pow(zoom, rate) : zoom;
    const limit = Math.max(1, fitX, fitY, zoom / natural);
    view.sx = direction * Math.min(limit, fitX * k);
    view.tail = Math.min(1, (fitX * fitTail * k) / Math.abs(view.sx));
    view.sy = Math.min(limit, fitY * k);
  }
  function position(x = view.width / 2, y = view.height / 2): Position {
    return { x: worldX(view, x), y: (y - view.y) / view.sy, zoom };
  }
  function restore(point: Position, x = view.width / 2, y = view.height / 2) {
    setZoom(point.zoom);
    move(x + view.x - screenX(view, point.x), y - point.y * view.sy);
  }
  function remember() {
    if (!view.width) return;
    positions.delete(state.entry);
    positions.set(state.entry, position());
    if (positions.size > 100) positions.delete(positions.keys().next().value!);
  }
  function scale(factor: number, x?: number, y?: number) {
    if (editing) return;
    clearHover();
    restore({ ...position(x, y), zoom: zoom * factor }, x, y);
  }
  function reset() {
    clearHover();
    const { left, right, top, bottom } = layout.bounds;
    setZoom(1);
    view.x = 0;
    move((view.width - screenX(view, left) - screenX(view, right)) / 2, (view.height - (top + bottom) * view.sy) / 2);
  }
  function fit() {
    if (editing) return;
    if (state.name && !state.streamInbox) state.open('');
    else reset();
  }
  function reveal() {
    const node = layout.byName.get(state.name);
    if (!node?.depth) return reset();
    clearHover();
    const x = screenX(view, node.x),
      y = view.y + view.sy * node.y;
    if (
      view.sy > 0.55 &&
      x > 0 &&
      x < view.width &&
      y > 0 &&
      y < view.height &&
      labels.some((label) => label.node === node && label.w >= 85)
    )
      return queue();
    const target = Math.min(8, 1 / Math.min(fitX * fitTail, fitY));
    restore({ x: node.x, y: node.y, zoom: Math.max(zoom, target) });
  }
  const observer = new ResizeObserver(
    ([
      {
        contentRect: { width, height },
      },
    ]) => {
      if (!width || !height) return;
      clearHover();
      const saved = view.width ? position() : positions.get(state.entry);
      const dpr = window.devicePixelRatio;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      view.width = width;
      view.height = height;
      measure();
      if (saved) restore(saved);
      else if (state.streamInbox && fitY > 0.55 && fitX * fitTail > 0.55) reset();
      else reveal();
      if (state.streamInbox && editing && hover) openCard(hover, true);
    },
  );
  observer.observe(canvas);

  function measure() {
    const { width, height } = view;
    const { left, right, top, bottom } = layout.bounds;
    const depth = width > 950 ? 3 : width > 680 ? 2 : 1;
    view.split = Math.max(
      ...layout.columns.filter((c) => c[0].depth <= depth).map(([n]) => Math.abs(n.x) + n.width / 2),
    );
    const inner = Math.min(view.split, right) - Math.max(-view.split, left);
    const outer = right - left - inner;
    const space = Math.max(1, width - 32);
    fitTail = outer ? Math.min(1, Math.max(space * 0.15, space - inner) / outer) : 1;
    fitX = Math.min(space / (inner + outer * fitTail), 1.2);
    fitY = clamp((height - 30) / (bottom - top), 0.00001, 1.2);
    labels = [];
  }

  function pick(x: number, y: number) {
    const n =
      labels.find((label) => Math.abs(x - label.x) < label.w / 2 && Math.abs(y - label.y) < label.h / 2)?.node ??
      hitTag(layout, worldX(view, x), (y - view.y) / view.sy);
    return n?.depth ? n : undefined;
  }
  const controller = new AbortController();
  const signal = controller.signal;
  let drag: { x: number; y: number; left: number; top: number; moved: boolean } | undefined;
  canvas.addEventListener(
    'pointerdown',
    (e) => {
      if (e.button !== 0 || !e.isPrimary || editing) return;
      clearHover();
      canvas.setPointerCapture(e.pointerId);
      drag = { x: e.clientX, y: e.clientY, left: view.x, top: view.y, moved: false };
    },
    { signal },
  );
  canvas.addEventListener(
    'pointermove',
    (e) => {
      if (!e.isPrimary || editing || pinned) return;
      if (drag) {
        const dx = e.clientX - drag.x,
          dy = e.clientY - drag.y;
        if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3) return;
        drag.moved = true;
        canvas.style.cursor = 'grabbing';
        move(drag.left + dx, drag.top + dy);
        return;
      }
      pointerX = e.offsetX;
      pointerY = e.offsetY;
      const node = pick(pointerX, pointerY);
      if (node === hover) return;
      clearHover();
      queue();
      if (!node) return;
      hover = node;
      canvas.style.cursor = 'pointer';
      tip.textContent = node.tag.name + ' · ' + state.count(node);
      tip.hidden = false;
      hoverTimer = window.setTimeout(() => {
        if (hover) openCard(hover);
      }, 1000);
      tip.style.left = clamp(screenX(view, node.x) - tip.offsetWidth / 2, 4, view.width - tip.offsetWidth - 4) + 'px';
      const above = view.y + node.y * view.sy - tip.offsetHeight - 24;
      tip.style.top = (above < 0 ? view.y + node.y * view.sy + 24 : above) + 'px';
    },
    { signal },
  );
  canvas.addEventListener(
    'lostpointercapture',
    () => {
      drag = undefined;
      canvas.style.cursor = '';
    },
    { signal },
  );
  canvas.parentElement!.addEventListener(
    'pointerleave',
    () => {
      if (pinned) return;
      clearHover();
      queue();
    },
    { signal },
  );
  canvas.addEventListener(
    'pointerup',
    (e) => {
      if (!e.isPrimary || !drag || drag.moved) return;
      const node = pick(e.offsetX, e.offsetY);
      if (!node) return fit();
      if (state.streamInbox) {
        pointerX = e.offsetX;
        pointerY = e.offsetY;
        if (node.tag.name === state.name) return openCard(node, true);
        clicked = node.tag.name;
      }
      state.openTag(node.tag.name);
    },
    { signal },
  );
  canvas.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      scale(Math.exp(-clamp(e.deltaY * (e.deltaMode ? 0.055 : 0.0028), -0.5, 0.5)), e.offsetX, e.offsetY);
    },
    { passive: false, signal },
  );
  document.addEventListener(
    'keydown',
    (e) => {
      const el = e.target as HTMLElement;
      const browser = canvas.closest('.tag-browser');
      if (
        editing ||
        !browser ||
        (el !== document.body && !browser.contains(el)) ||
        e.defaultPrevented ||
        el.closest('input,textarea,select') ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey
      )
        return;
      if (e.key.startsWith('Arrow')) clearHover();
      switch (e.key) {
        case '/':
          browser.querySelector('input')?.focus();
          break;
        case 'Escape':
        case '0':
          if (e.key === 'Escape' && state.streamInbox && hover) map.dismiss();
          else fit();
          break;
        case '+':
        case '=':
          scale(1.25);
          break;
        case '-':
          scale(0.8);
          break;
        case 'ArrowLeft':
          move(view.x + 60, view.y);
          break;
        case 'ArrowRight':
          move(view.x - 60, view.y);
          break;
        case 'ArrowUp':
          move(view.x, view.y + 60);
          break;
        case 'ArrowDown':
          move(view.x, view.y - 60);
          break;
        default:
          return;
      }
      e.preventDefault();
    },
    { signal },
  );
  const map = {
    setEditing(value: boolean) {
      editing = value;
      if (state.streamInbox) {
        if (value && hover) openCard(hover, true);
        state.streamInbox.onEditing(value);
      }
    },
    dismiss() {
      clearHover();
      queue();
    },
    fit,
    scale,
    update(next: MapState) {
      const previous = state;
      const changed = previous && previous.entry !== next.entry;
      if (changed) {
        remember();
        if (!pinned || next.name !== hover?.tag.name) clearHover();
      }
      state = next;
      if (!view.width) {
        layout = next.layout;
        return;
      }
      const saved = changed && positions.get(next.entry);
      if (layout !== next.layout) {
        const center = position();
        layout = next.layout;
        // An unrelated live refresh must not interrupt a hover or a draft.
        if (hover) {
          const nextNode = layout.byName.get(hover.tag.name);
          if (!nextNode && editing) map.setEditing(false);
          if (nextNode && (editing || pinned || (nextNode.x === hover.x && nextNode.y === hover.y))) hover = nextNode;
          else clearHover();
        }
        measure();
        restore(center);
      }
      // A click pins only after its URL selection reaches the map. History visits restore their own camera.
      const selected = previous.name !== next.name;
      const target = selected && clicked === next.name && layout.byName.get(next.name);
      if (selected) clicked = undefined;
      if (saved) restore(saved);
      else if (target) openCard(target, true);
      else if (selected && !pinned) reveal();
      else if (previous.type !== next.type || previous.streamInbox?.query !== next.streamInbox?.query) queue();
    },
    destroy() {
      clearTimeout(hoverTimer);
      if (editing) map.setEditing(false);
      remember();
      theme.disconnect();
      observer.disconnect();
      controller.abort();
      cancelAnimationFrame(frame);
      palette.dispose();
    },
  };
  return map;
}
