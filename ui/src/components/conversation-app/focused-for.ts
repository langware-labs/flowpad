import { useCallback, useEffect, useRef } from 'react';

const LOOK_EVERY_MS = 100;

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
