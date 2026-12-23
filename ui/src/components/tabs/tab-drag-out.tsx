/**
 * The strip's chip drag, and dragging a chip OUT of a nested strip (the Vibe workspace's) onto the global one.
 * The nested strip owns the gesture: the dragged title follows the pointer, and a
 * line marks the gap it would drop into. Releasing anywhere else does nothing.
 */
import React, { forwardRef, useImperativeHandle, useState } from 'react';
import { createPortal } from 'react-dom';

/** On the root of a strip that accepts dropped tabs. */
export const TAB_DROP_TARGET = 'data-tab-drop-target';
const CHIP_KEY = 'data-terminal-target';
const DRAG_START_PX = 5;

export interface DropGap {
  after: string | null;
  before: string | null;
}

/** The gap under `clientX`: between the last chip the pointer has passed (`after`) and
 *  the first still ahead (`before`) — "passed" follows the reading direction. */
export function dropGapAt(chips: Iterable<[string, Element]>, clientX: number, dir: string): DropGap {
  let after: string | null = null;
  for (const [key, el] of chips) {
    const r = el.getBoundingClientRect();
    const mid = r.left + r.width / 2;
    if (dir === 'rtl' ? clientX > mid : clientX < mid) return { after, before: key };
    after = key;
  }
  return { after, before: null };
}

export interface DropSpot extends DropGap {
  line: { x: number; top: number; height: number };
}

export function dropSpotAt(x: number, y: number, dir: string): DropSpot | null {
  for (const strip of document.querySelectorAll(`[${TAB_DROP_TARGET}]`)) {
    const box = strip.getBoundingClientRect();
    if (x < box.left || x > box.left + box.width || y < box.top || y > box.top + box.height) continue;
    const chips = new Map([...strip.querySelectorAll(`[${CHIP_KEY}]`)].map((el) => [el.getAttribute(CHIP_KEY)!, el]));
    const gap = dropGapAt(chips, x, dir);
    const beside = chips.get(gap.before ?? gap.after ?? '')?.getBoundingClientRect() ?? box;
    // The line sits on the neighbour's edge that faces the gap.
    const onLeft = chips.size === 0 || gap.before !== null ? dir !== 'rtl' : dir === 'rtl';
    return { ...gap, line: { x: onLeft ? beside.left : beside.left + beside.width, top: box.top, height: box.height } };
  }
  return null;
}

/** One press on a chip that may become a drag: nothing fires until the pointer has gone
 *  past the threshold, and `onEnd` then says whether it was dropped or cancelled. */
export function trackChipDrag(
  e: React.PointerEvent,
  handlers: {
    distance: (dx: number, dy: number) => number;
    onStart: () => void;
    onMove: (ev: PointerEvent) => void;
    onEnd: (ev: PointerEvent, dropped: boolean) => void;
  },
): void {
  const { clientX, clientY } = e;
  let moved = false;
  const onMove = (ev: PointerEvent) => {
    if (!moved) {
      if (handlers.distance(ev.clientX - clientX, ev.clientY - clientY) < DRAG_START_PX) return;
      moved = true;
      handlers.onStart();
    }
    handlers.onMove(ev);
  };
  const finish = (ev: PointerEvent) => {
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', finish);
    window.removeEventListener('pointercancel', finish);
    if (moved) handlers.onEnd(ev, ev.type === 'pointerup');
  };
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', finish);
  window.addEventListener('pointercancel', finish);
}

interface DragOutState {
  title: string;
  x: number;
  y: number;
  spot: DropSpot | null;
}

export type ShowDragOut = (drag: DragOutState | null) => void;

/** The title under the pointer and the drop line. Its ref is the setter, so a move
 *  re-renders this alone and not the strip's chips. */
export const DragOutOverlay = forwardRef<ShowDragOut>(function DragOutOverlay(_props, ref) {
  const [drag, setDrag] = useState<DragOutState | null>(null);
  useImperativeHandle(ref, () => setDrag, []);
  if (!drag) return null;
  return createPortal(
    <div className="pointer-events-none fixed inset-0 z-50">
      {drag.spot && (
        <div
          data-testid="tab-drop-line"
          className="absolute w-0.5 -translate-x-1/2 bg-primary"
          style={{ left: drag.spot.line.x, top: drag.spot.line.top, height: drag.spot.line.height }}
        />
      )}
      <div
        className="absolute max-w-[200px] truncate rounded-md border border-border bg-background px-3 py-1.5 text-sm font-medium text-foreground shadow-md"
        style={{ left: drag.x + 10, top: drag.y + 10 }}
      >
        {drag.title}
      </div>
    </div>,
    document.body,
  );
});
