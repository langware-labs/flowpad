/** The editor canvas pieces: a box fitted to the image's aspect, the brush mask overlay, the before/after split. */
import { Trans } from '@lingui/react/macro';
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

import { clientToNatural, drawStroke } from '@src/components/image-annotator/draw';
import type { Stroke } from '@src/components/image-annotator/types';
import { cn } from '@src/lib/utils';

/** A box of the image's aspect ratio, as large as fits the parent (object-fit: contain), centered. */
export function FittedStage({
  width,
  height,
  className,
  children,
}: {
  width: number;
  height: number;
  className?: string;
  children: ReactNode;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const measure = () => {
      const cw = host.clientWidth;
      const ch = host.clientHeight;
      if (!width || !height || !cw || !ch) return;
      const scale = Math.min(cw / width, ch / height, 1);
      const next = { w: Math.floor(width * scale), h: Math.floor(height * scale) };
      // Only a real change re-renders: an equal box must not feed the observer back into itself.
      setBox((prev) => (Math.abs(prev.w - next.w) < 2 && Math.abs(prev.h - next.h) < 2 ? prev : next));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(host);
    return () => ro.disconnect();
  }, [width, height]);
  return (
    <div ref={hostRef} className="flex h-full min-h-0 w-full min-w-0 items-center justify-center overflow-hidden">
      <div className={cn('relative', className)} style={{ width: box.w, height: box.h }}>
        {children}
      </div>
    </div>
  );
}

function brandColor(): string {
  const raw = getComputedStyle(document.documentElement).getPropertyValue('--brand').trim();
  return raw ? `hsl(${raw})` : '#7c3aed';
}

/** The brush overlay: strokes in natural pixels, shown in the brand color at ~45%. */
export function MaskOverlay({
  width,
  height,
  strokes,
  brushSize,
  enabled,
  onStroke,
}: {
  width: number;
  height: number;
  strokes: readonly Stroke[];
  brushSize: number;
  enabled: boolean;
  onStroke: (stroke: Stroke) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const live = useRef<Stroke | null>(null);

  const redraw = useCallback(() => {
    const ctx = canvasRef.current?.getContext('2d');
    if (!ctx) return;
    ctx.clearRect(0, 0, width, height);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    const color = brandColor();
    for (const s of strokes) drawStroke(ctx, { ...s, color });
    if (live.current) drawStroke(ctx, { ...live.current, color });
  }, [strokes, width, height]);

  useEffect(redraw, [redraw]);

  const point = (e: React.PointerEvent<HTMLCanvasElement>) =>
    clientToNatural(e.currentTarget.getBoundingClientRect(), width, height, e.clientX, e.clientY);

  return (
    <canvas
      ref={canvasRef}
      width={width}
      height={height}
      className={cn('absolute inset-0 h-full w-full opacity-[0.45]', enabled && 'cursor-crosshair')}
      style={{ pointerEvents: enabled ? 'auto' : 'none', touchAction: 'none' }}
      data-testid="image-editor-mask"
      onPointerDown={(e) => {
        if (!enabled) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        live.current = { tool: 'pen', color: '', width: brushSize, points: [point(e)] };
        redraw();
      }}
      onPointerMove={(e) => {
        if (!live.current) return;
        live.current.points.push(point(e));
        redraw();
      }}
      onPointerUp={() => {
        const stroke = live.current;
        live.current = null;
        if (stroke) {
          // A click with no movement still paints a dot.
          if (stroke.points.length === 1) stroke.points.push({ ...stroke.points[0] });
          onStroke(stroke);
        }
      }}
    />
  );
}

/** Before/after split: the after image clipped from the handle rightward; drag the ⇔ knob. */
export function CompareSplit({
  width,
  height,
  before,
  after,
}: {
  width: number;
  height: number;
  before: string;
  after: string;
}) {
  const [pos, setPos] = useState(50);
  const boxRef = useRef<HTMLDivElement>(null);
  const move = (clientX: number) => {
    const rect = boxRef.current?.getBoundingClientRect();
    if (!rect || !rect.width) return;
    setPos(Math.min(100, Math.max(0, ((clientX - rect.left) / rect.width) * 100)));
  };
  return (
    <FittedStage width={width} height={height}>
      <div
        ref={boxRef}
        className="absolute inset-0 select-none overflow-hidden rounded"
        data-testid="image-editor-compare"
        style={{ touchAction: 'none' }}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          move(e.clientX);
        }}
        onPointerMove={(e) => {
          if (e.buttons) move(e.clientX);
        }}
      >
        <img src={before} alt="" draggable={false} className="absolute inset-0 h-full w-full object-contain" />
        <img
          src={after}
          alt=""
          draggable={false}
          className="absolute inset-0 h-full w-full object-contain"
          style={{ clipPath: `inset(0 0 0 ${pos}%)` }}
        />
        <div
          className="absolute bottom-0 top-0 w-0.5 cursor-ew-resize bg-white shadow-[0_0_6px_rgba(0,0,0,.6)]"
          style={{ left: `${pos}%` }}
        >
          <span className="absolute left-[-13px] top-1/2 -mt-3.5 flex h-7 w-7 items-center justify-center rounded-full bg-white text-xs text-neutral-900">
            ⇔
          </span>
        </div>
        <span className="absolute left-2 top-2 rounded bg-black/60 px-1.5 text-[11px] text-white">
          <Trans>Before</Trans>
        </span>
        <span className="absolute right-2 top-2 rounded bg-black/60 px-1.5 text-[11px] text-white">
          <Trans>After</Trans>
        </span>
      </div>
    </FittedStage>
  );
}
