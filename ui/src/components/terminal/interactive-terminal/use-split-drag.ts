import { useCallback, useRef, useState } from 'react';

/**
 * A table beside a detail panel, split by a divider the user drags: the table's share of the
 * width (kept within 20–80%), the container it is measured against, and the divider's mousedown.
 */
export function useSplitDrag(initialPct: number) {
  const [splitPct, setSplitPct] = useState(initialPct);
  const splitContainerRef = useRef<HTMLDivElement>(null);

  const handleDragStart = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    const onMove = (ev: MouseEvent) => {
      if (!splitContainerRef.current) return;
      const rect = splitContainerRef.current.getBoundingClientRect();
      const pct = ((ev.clientX - rect.left) / rect.width) * 100;
      setSplitPct(Math.max(20, Math.min(80, pct)));
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }, []);

  return { splitPct, splitContainerRef, handleDragStart };
}
