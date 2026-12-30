import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';

const LOOK_EVERY_MS = 100;

/** How long the person must have been in this window before a yes counts: a page can bring the window under a press
 *  meant for something else. */
export const IN_WINDOW_MS = 1000;

/**
 * How long (ms) the person has been in this window without a break; 0 while they are in another. It is looked at, not
 * heard: a press inside an app's frame takes the window's focus event with it, and so does coming back to one.
 * `on`: whether anything asks (it costs a timer).
 */
export function useFocusedFor(on: boolean): () => number {
  const since = useRef<number | null>(null);
  useEffect(() => {
    if (!on) return;
    let looked = performance.now();
    const look = () => {
      const now = performance.now();
      const missed = now - looked > 10 * LOOK_EVERY_MS; // the timer was held back: they may have been away
      looked = now;
      since.current = document.hasFocus() ? (missed ? now : (since.current ?? now)) : null;
    };
    look();
    const timer = setInterval(look, LOOK_EVERY_MS);
    return () => {
      clearInterval(timer);
      since.current = null;
    };
  }, [on]);
  return useCallback(() => (since.current === null ? 0 : performance.now() - since.current), []);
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
  const focusedFor = useFocusedFor(true);
  const [read, setRead] = useState<string | null>(null);
  useEffect(() => {
    let since = performance.now();
    let place: string | null = null;
    const timer = setInterval(() => {
      const now = performance.now();
      const at = element ? element.current && placeOf(element.current) : '';
      if (at === null || at !== (place ?? at)) since = now;
      place = at;
      setRead(Math.min(focusedFor(), now - since) >= IN_WINDOW_MS ? what : null);
    }, LOOK_EVERY_MS);
    return () => clearInterval(timer);
  }, [focusedFor, what, element]);
  return read === what;
}
