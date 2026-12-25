import { useLayoutEffect, useRef, type ReactNode } from 'react';

// Read row geometry after layout. One SVG serves the entire visible map, with no running simulation.
export function TagBrowserMap({ children }: { children: ReactNode }) {
  const svg = useRef<SVGSVGElement>(null);
  useLayoutEffect(() => {
    const layer = svg.current!;
    const map = layer.parentElement!;
    const draw = () => drawMap(layer);
    const observer = new ResizeObserver(draw);
    observer.observe(map);
    observer.observe(map.querySelector('.tb-origin')!);
    map.addEventListener('scroll', draw, true);
    return () => {
      observer.disconnect();
      map.removeEventListener('scroll', draw, true);
    };
  }, []);
  useLayoutEffect(() => drawMap(svg.current!));
  return (
    <>
      <svg ref={svg} aria-hidden="true" className="tb-curves" />
      {children}
    </>
  );
}

function drawMap(layer: SVGSVGElement) {
  const map = layer.parentElement!;
  const origin = map.querySelector<HTMLElement>('.tb-origin')!;
  const parents = map.querySelector<HTMLElement>('.tb-parents .tb-list');
  const bounds = map.getBoundingClientRect();
  const rtl = getComputedStyle(map).direction === 'rtl';
  const paths: SVGPathElement[] = [];
  function connect(from: Element, to: Element, color: string, dashed = false, offset = 0, endOffset = 0) {
    const a = from.getBoundingClientRect();
    const b = to.getBoundingClientRect();
    if (!a.width || !b.width) return;
    const x = (rtl ? a.left : a.right) - bounds.left;
    const end = (rtl ? b.right : b.left) - bounds.left + (to.tagName === 'H2' ? (rtl ? 8 : -8) : 0);
    if (rtl ? end >= x : x >= end) return;
    const y = a.top + a.height / 2 - bounds.top + offset;
    const target = b.top + b.height / 2 - bounds.top + endOffset;
    const mid = (x + end) / 2;
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', `M${x} ${y} C${mid} ${y}, ${mid} ${target}, ${end} ${target}`);
    path.setAttribute('stroke', color);
    if (dashed) path.setAttribute('stroke-dasharray', '5 5');
    paths.push(path);
  }
  if (parents) {
    const clip = parents.getBoundingClientRect();
    const title = origin.querySelector('h2')!;
    for (const row of parents.children) {
      const box = row.getBoundingClientRect();
      if (box.top + box.height / 2 < clip.top || box.bottom - box.height / 2 > clip.bottom) continue;
      const exact = row.hasAttribute('aria-current');
      connect(row, title, exact ? 'var(--tb-active)' : 'var(--tb-muted)', !exact);
    }
  }
  /** The curves from a point to the rows of the next column; `into`: from the rows of the one before it to the point. */
  function fan(selector: string, into = false) {
    const source = map.querySelector(selector);
    const side = source?.closest('section');
    const rows = (into ? side?.previousElementSibling : side?.nextElementSibling)?.querySelectorAll<HTMLElement>('.tb-row');
    if (!source || !rows?.length) return;
    const clip = rows[0].parentElement!.getBoundingClientRect();
    const step = Math.min(6, 36 / rows.length);
    rows.forEach((row, i) => {
      const box = row.getBoundingClientRect();
      const center = box.top + box.height / 2;
      if (center < clip.top || center > clip.bottom) return;
      const spread = (i - (rows.length - 1) / 2) * step;
      if (into) connect(row, source, row.style.color, false, 0, spread);
      else connect(source, row, row.style.color, false, spread);
    });
  }
  fan('.tb-in', true);
  fan('.tb-hub:not(.tb-in)');
  fan('.tb-preview');
  layer.replaceChildren(...paths);
}
