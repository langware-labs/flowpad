import { useEffect, useRef } from 'react';

import { animateGlow } from '@src/lib/animate-glow';
import { cn } from '@src/lib/utils';

/**
 * The small count chip that rides an icon button — unread stream inbox, unopened
 * bookmarks. Absolutely positioned, so its host only has to be `relative`.
 *
 * Module scope, not declared inside a component: a component defined in a render
 * body is a NEW type every render, so React would remount the span rather than
 * reconcile it. Shared because the rail and the navigation bar both carry one
 * and a second copy would drift on size or color.
 *
 * The default placement is the rail's 20px glyph. `className` exists for a
 * tighter host — the bar's star is 14px, where the rail's inset would put the
 * chip in the middle of the icon.
 *
 * `urgent` is the red chip: something is going on right now (a meeting in progress).
 *
 * `glowOnIncrease` plays the one-shot notification glow (the one a shown tab
 * gets) each time the count goes up.
 */
export function NavBadge({
  count,
  className,
  testId,
  glowOnIncrease,
  urgent,
}: {
  count: number;
  className?: string;
  testId?: string;
  glowOnIncrease?: boolean;
  urgent?: boolean;
}) {
  const chip = useRef<HTMLSpanElement>(null);
  const previous = useRef(count);
  useEffect(() => {
    const rose = count > previous.current;
    previous.current = count;
    if (glowOnIncrease && rose && chip.current) animateGlow(chip.current);
  }, [count, glowOnIncrease]);
  if (count <= 0) return null;
  return (
    <span
      ref={chip}
      data-testid={testId}
      className={cn(
        'pointer-events-none absolute end-1 top-1 flex h-4 min-w-4 items-center justify-center rounded-full px-0.5 text-[9px] font-bold leading-none text-white',
        urgent ? 'bg-red-600' : 'bg-blue-600',
        className,
      )}
    >
      {count > 99 ? '99+' : count}
    </span>
  );
}
