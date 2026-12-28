import { useLingui } from '@lingui/react/macro';
import { Maximize, Minus, MoveHorizontal, MoveVertical, Plus } from 'lucide-react';
import { useEffect, useRef, useState, type ImgHTMLAttributes } from 'react';

/** `scale` 1 is the image fitted to the viewer; `x`/`y` move its centre, in screen pixels. */
export interface View {
  scale: number;
  x: number;
  y: number;
}

/** The image's fitted size and the area it is shown in. */
export interface Frame {
  width: number;
  height: number;
  areaWidth: number;
  areaHeight: number;
}

export const FIT: View = { scale: 1, x: 0, y: 0 };
const STEP = 1.5;
/** How far past its real pixels an image can be enlarged. */
const MAX_OVER_NATURAL = 8;

/** Keep the image over the area: centred while it fits, never dragged past its own edge. */
export function clampView(view: View, frame: Frame, maxScale: number): View {
  const scale = Math.min(Math.max(view.scale, 1), Math.max(maxScale, 1));
  const limitX = Math.max(0, (frame.width * scale - frame.areaWidth) / 2);
  const limitY = Math.max(0, (frame.height * scale - frame.areaHeight) / 2);
  return {
    scale,
    x: Math.min(Math.max(view.x, -limitX), limitX),
    y: Math.min(Math.max(view.y, -limitY), limitY),
  };
}

/** Zoom to `scale`, keeping the image point under (`px`, `py`) — measured from the area's centre — in place. */
export function zoomAt(view: View, scale: number, px: number, py: number, frame: Frame, maxScale: number): View {
  const next = clampView({ ...view, scale }, frame, maxScale).scale;
  const ratio = next / view.scale;
  return clampView({ scale: next, x: px - (px - view.x) * ratio, y: py - (py - view.y) * ratio }, frame, maxScale);
}

const BUTTON = 'flex h-7 w-7 items-center justify-center rounded hover:bg-accent disabled:opacity-40';

/**
 * An image that zooms and pans: pinch or Ctrl/⌘ + wheel zooms at the pointer, the wheel or a drag
 * moves a zoomed image, a double click switches between fitted and real size.
 */
export function ZoomableImage({ className, ...img }: ImgHTMLAttributes<HTMLImageElement>) {
  const { t } = useLingui();
  const areaRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [view, setView] = useState<View>(FIT);
  const drag = useRef<{ x: number; y: number } | null>(null);

  const measure = () => {
    const area = areaRef.current;
    const image = imgRef.current;
    if (!area || !image || !image.offsetWidth || !image.naturalWidth) return null;
    const frame: Frame = {
      width: image.offsetWidth,
      height: image.offsetHeight,
      areaWidth: area.clientWidth,
      areaHeight: area.clientHeight,
    };
    /** The scale that shows the image's real pixels. */
    const natural = image.naturalWidth / image.offsetWidth;
    return { frame, natural, maxScale: natural * MAX_OVER_NATURAL, rect: area.getBoundingClientRect() };
  };

  /** Change the view through the latest measurements. */
  const change = (next: (view: View, m: NonNullable<ReturnType<typeof measure>>) => View) => {
    const m = measure();
    if (m) setView((current) => next(current, m));
  };
  const zoomBy = (factor: number, clientX?: number, clientY?: number) =>
    change((current, m) => {
      const px = clientX === undefined ? 0 : clientX - m.rect.left - m.rect.width / 2;
      const py = clientY === undefined ? 0 : clientY - m.rect.top - m.rect.height / 2;
      return zoomAt(current, current.scale * factor, px, py, m.frame, m.maxScale);
    });

  const fit = (to: (frame: Frame) => View) => change((_, m) => clampView(to(m.frame), m.frame, m.maxScale));

  // React's wheel listener is passive; stopping the page zoom needs a real one.
  const wheelRef = useRef<(e: WheelEvent) => void>(() => {});
  wheelRef.current = (e) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      zoomBy(Math.exp(-e.deltaY / 100), e.clientX, e.clientY);
    } else if (view.scale > 1) {
      e.preventDefault();
      change((current, m) =>
        clampView({ ...current, x: current.x - e.deltaX, y: current.y - e.deltaY }, m.frame, m.maxScale),
      );
    }
  };
  useEffect(() => {
    const area = areaRef.current;
    if (!area) return;
    const onWheel = (e: WheelEvent) => wheelRef.current(e);
    area.addEventListener('wheel', onWheel, { passive: false });
    return () => area.removeEventListener('wheel', onWheel);
  }, []);

  // A resized viewer keeps the image inside it.
  useEffect(() => {
    const area = areaRef.current;
    if (!area) return;
    const ro = new ResizeObserver(() => change((current, m) => clampView(current, m.frame, m.maxScale)));
    ro.observe(area);
    return () => ro.disconnect();
    // `change` reads only refs and the state setter.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const m = measure();
  const percent = m ? Math.round((view.scale / m.natural) * 100) : null;
  const zoomed = view.scale > 1;

  return (
    <div
      ref={areaRef}
      className="flex h-full w-full items-center justify-center overflow-hidden"
      style={{ touchAction: 'none', cursor: zoomed ? 'grab' : undefined }}
      data-testid="media-viewer-zoom-area"
      onPointerDown={(e) => {
        if (!zoomed || e.button !== 0 || (e.target as HTMLElement).closest('button')) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = { x: e.clientX, y: e.clientY };
      }}
      onPointerMove={(e) => {
        const from = drag.current;
        if (!from) return;
        const dx = e.clientX - from.x;
        const dy = e.clientY - from.y;
        drag.current = { x: e.clientX, y: e.clientY };
        change((current, mm) => clampView({ ...current, x: current.x + dx, y: current.y + dy }, mm.frame, mm.maxScale));
      }}
      onPointerUp={() => (drag.current = null)}
      onPointerCancel={() => (drag.current = null)}
      onDoubleClick={(e) => {
        if ((e.target as HTMLElement).closest('button')) return;
        change((current, mm) => {
          if (current.scale > 1) return FIT;
          const px = e.clientX - mm.rect.left - mm.rect.width / 2;
          const py = e.clientY - mm.rect.top - mm.rect.height / 2;
          // Real size; an image already shown at real size or larger doubles instead.
          return zoomAt(current, mm.natural > 1 ? mm.natural : 2, px, py, mm.frame, mm.maxScale);
        });
      }}
    >
      <img
        {...img}
        ref={imgRef}
        draggable={false}
        className={className}
        style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }}
      />
      {percent !== null && (
        <div
          className="absolute bottom-2 right-3 z-10 flex items-center gap-0.5 rounded-md border border-border bg-background/90 p-0.5 text-xs text-foreground opacity-0 transition-opacity group-hover:opacity-100 pointer-coarse:opacity-100"
          data-testid="media-viewer-zoom"
        >
          <button
            type="button"
            className={BUTTON}
            title={t`Zoom out`}
            aria-label={t`Zoom out`}
            disabled={!zoomed}
            onClick={() => zoomBy(1 / STEP)}
          >
            <Minus className="h-4 w-4" />
          </button>
          <span className="min-w-10 text-center tabular-nums" data-testid="media-viewer-zoom-percent">
            {percent}%
          </span>
          <button
            type="button"
            className={BUTTON}
            title={t`Zoom in`}
            aria-label={t`Zoom in`}
            disabled={!!m && view.scale >= m.maxScale}
            onClick={() => zoomBy(STEP)}
          >
            <Plus className="h-4 w-4" />
          </button>
          <span className="mx-0.5 h-4 w-px bg-border" />
          <button
            type="button"
            className={BUTTON}
            title={t`Fit width`}
            aria-label={t`Fit width`}
            data-testid="media-viewer-fit-width"
            // Starts at the top of the image.
            onClick={() => fit((f) => ({ scale: f.areaWidth / f.width, x: 0, y: Infinity }))}
          >
            <MoveHorizontal className="h-4 w-4" />
          </button>
          <button
            type="button"
            className={BUTTON}
            title={t`Fit height`}
            aria-label={t`Fit height`}
            data-testid="media-viewer-fit-height"
            // Starts at the left of the image.
            onClick={() => fit((f) => ({ scale: f.areaHeight / f.height, x: Infinity, y: 0 }))}
          >
            <MoveVertical className="h-4 w-4" />
          </button>
          <button
            type="button"
            className={BUTTON}
            title={t`Fit screen`}
            aria-label={t`Fit screen`}
            data-testid="media-viewer-fit-screen"
            onClick={() => setView(FIT)}
          >
            <Maximize className="h-4 w-4" />
          </button>
        </div>
      )}
    </div>
  );
}
