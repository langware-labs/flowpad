import { Suspense, useCallback, useEffect, useRef, useState, type ComponentType, type ReactNode, type RefObject } from 'react';
import { ErrorBoundary } from '@src/components/error-boundary/error-boundary';
import { deepEqual } from '@sdk/utils/deep-equal';
import { closeShown, DEFAULT_DURATION_MS, resizeToast } from './notify';
import { isBehind, useToastStackStore } from './toast-stack-store';
import type { NotificationData } from './types';
import type { NotificationWidgetProps, WidgetState } from './widget-registry';

/** How long a notification with something to press stays. */
const ASKS_DURATION_MS = 10_000;
const TICK_MS = 100;
const PLAIN: WidgetState = { shows: false, asks: false, held: false };

/**
 * What is registered for the thing a toast is about, drawn in it. Until it shows something the toast is a plain one, on
 * sonner's own time; from then on its time runs here. Only a toast on screen runs one: a burst of messages starts three.
 */
export function ToastWidget({ data, Widget, plain, quiet }: {
  data: NotificationData;
  Widget: ComponentType<NotificationWidgetProps>;
  /** The toast's actions while the widget has nothing to press. */
  plain: ReactNode;
  /** The same ones beside buttons that matter more. */
  quiet: ReactNode;
}) {
  const [state, setState] = useState(PLAIN);
  const place = useRef<HTMLDivElement>(null);
  const behind = useToastStackStore((stack) => isBehind(stack.ids, data.id));
  const here = !behind || state.held;
  const { shows, asks, held } = here ? state : PLAIN;
  const say = useCallback((next: WidgetState) => setState((was) => (deepEqual(was, next) ? was : next)), []);
  useEffect(() => {
    if (!here) setState(PLAIN);
  }, [here]);
  // Once it showed something the toast's time runs here, also while it waits behind newer ones.
  const [ours, setOurs] = useState(false);
  if (shows && !ours) setOurs(true);
  useMeasured(data, place, ours, here);
  useTimeLeft(data, place, ours ? (asks ? ASKS_DURATION_MS : DEFAULT_DURATION_MS[data.level]) : null, held);

  if (!here || !data.about) return plain;
  return (
    <ErrorBoundary fallback={plain} label="notification widget">
      <div ref={place}>
        <Suspense fallback={null}>
          <Widget about={data.about} actions={quiet} onState={say} />
        </Suspense>
      </div>
      {!asks && plain}
    </ErrorBoundary>
  );
}

/** Take the toast off sonner's time, and have it measured again when what the widget draws changes size. */
function useMeasured(data: NotificationData, place: RefObject<HTMLElement>, on: boolean, here: boolean): void {
  useEffect(() => {
    if (!on) return;
    resizeToast(data);
    if (!here || !place.current) return;
    const watch = new ResizeObserver(() => resizeToast(data));
    watch.observe(place.current);
    return () => watch.disconnect();
  }, [on, here, data, place]);
}

/** Close the toast after `ms` on screen. The time stands still under the pointer, in a hidden window and while `held`,
 *  and starts over after that. */
function useTimeLeft(data: NotificationData, place: RefObject<HTMLElement>, ms: number | null, held: boolean): void {
  useEffect(() => {
    if (ms === null || held) return;
    let left = ms;
    let last = performance.now();
    const timer = setInterval(() => {
      const now = performance.now();
      const under = place.current?.closest<HTMLElement>('[data-sonner-toast]')?.dataset.expanded === 'true';
      if (!under && !document.hidden) left -= now - last;
      last = now;
      if (left > 0) return;
      clearInterval(timer);
      closeShown(data.id);
    }, TICK_MS);
    return () => clearInterval(timer);
  }, [data, place, ms, held]);
}
