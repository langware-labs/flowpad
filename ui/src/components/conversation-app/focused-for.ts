import { useCallback, useEffect, useRef, useState } from 'react';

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

/** Whether a yes on what has just been drawn counts yet: it was on screen, in this window, for `IN_WINDOW_MS`. */
export function useReadLongEnough(): boolean {
  const focusedFor = useFocusedFor(true);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const drawn = performance.now();
    const timer = setInterval(
      () => setReady(Math.min(focusedFor(), performance.now() - drawn) >= IN_WINDOW_MS),
      LOOK_EVERY_MS,
    );
    return () => clearInterval(timer);
  }, [focusedFor]);
  return ready;
}
