import type { RouterProvider } from 'react-router';
import type { ComponentProps } from 'react';

type DataRouter = ComponentProps<typeof RouterProvider>['router'];

/**
 * The same router, whose subscribers hear a navigation's `loading` state one frame late — and not at all when it
 * has settled by then. A warm loader (~2ms) then commits straight to `idle`, without a redundant full-tree render
 * of the page being left. An update the router marks as synchronous, or one that carries errors, is never held.
 */
export function skipSubFrameLoading(router: DataRouter): DataRouter {
  const subscribe: DataRouter['subscribe'] = (fn) => {
    let lastLocationKey = router.state.location.key;
    let pendingRaf: number | null = null;
    const cancelPending = () => {
      if (pendingRaf !== null) cancelAnimationFrame(pendingRaf);
      pendingRaf = null;
    };
    const unsubscribe = router.subscribe((state, opts) => {
      cancelPending();
      const isIntermediateLoading =
        state.navigation.state === 'loading' &&
        state.location.key === lastLocationKey &&
        !opts?.flushSync &&
        !opts?.viewTransitionOpts &&
        !state.errors;
      if (isIntermediateLoading) {
        pendingRaf = requestAnimationFrame(() => {
          pendingRaf = null;
          fn(state, opts);
        });
        return;
      }
      lastLocationKey = state.location.key;
      fn(state, opts);
    });
    return () => {
      cancelPending();
      unsubscribe();
    };
  };
  return Object.create(router, { subscribe: { value: subscribe } }) as DataRouter;
}
