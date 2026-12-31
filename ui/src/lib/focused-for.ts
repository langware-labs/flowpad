import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';

const LOOK_EVERY_MS = 100;

/** How long the person must have been in this window before a yes counts: a page can bring the window under a press
 *  meant for something else. */
export const IN_WINDOW_MS = 1000;

/** Answers how long (ms) the person has been in this window without a break; 0 while they are in another. Ask it often:
 *  a break is only seen when somebody looks. */
function windowClock(): () => number {
  let looked = performance.now();
  let since = document.hasFocus() ? looked : null;
  return () => {
    const now = performance.now();
    const missed = now - looked > 10 * LOOK_EVERY_MS; // the timer was held back: they may have been away
    looked = now;
    since = document.hasFocus() ? (missed ? now : (since ?? now)) : null;
    return since === null ? 0 : now - since;
  };
}

/**
 * How long (ms) the person has been in this window without a break. It is looked at, not heard: a press inside an app's
 * frame takes the window's focus event with it, and so does coming back to one.
 * `on`: whether anything asks (it costs a timer).
 */
export function useFocusedFor(on: boolean): () => number {
  const clock = useRef<(() => number) | null>(null);
  useEffect(() => {
    if (!on) return;
    clock.current = windowClock();
    const timer = setInterval(clock.current, LOOK_EVERY_MS);
    return () => {
      clearInterval(timer);
      clock.current = null;
    };
  }, [on]);
  return useCallback(() => clock.current?.() ?? 0, []);
}

/** Where it is on screen, or null when something lies over it. */
function placeOf(element: Element): string | null {
  const { x, y, width, height } = element.getBoundingClientRect();
  const top = document.elementFromPoint(x + width / 2, y + height / 2);
  return top && element.contains(top) ? `${Math.round(x)} ${Math.round(y)}` : null;
}

/**
 * Whether a yes on what is drawn counts yet: it was on screen, in this window, for `IN_WINDOW_MS`.
 * `what`: what it says; other words are read again. `element`: for what moves (a notification slides in under the
 * pointer, and out from behind another): it also lay in one place all that time, with nothing over it.
 */
export function useReadLongEnough(what = '', element?: RefObject<Element>): boolean {
  const [read, setRead] = useState<string | null>(null);
  useEffect(() => {
    const inWindowFor = windowClock();
    let since = performance.now();
    let place: string | null = null;
    const timer = setInterval(() => {
      const now = performance.now();
      const at = element ? element.current && placeOf(element.current) : '';
      if (at === null || at !== (place ?? at)) since = now;
      place = at;
      setRead(Math.min(inWindowFor(), now - since) >= IN_WINDOW_MS ? what : null);
    }, LOOK_EVERY_MS);
    return () => clearInterval(timer);
  }, [what, element]);
  return read === what;
}
