import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react';

/** A render/paint barrier, not a timer or an all-assets-ready promise. */
export class ContentReadiness {
  private pending = new Set<symbol>();
  private listeners = new Set<() => void>();
  private everReadyListeners = new Set<() => void>();
  private ready = false;
  private everReady = false;
  private frame: number | undefined;
  private mounted = false;

  getSnapshot = () => this.ready;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  getEverReadySnapshot = () => this.everReady;
  subscribeEverReady = (listener: () => void) => {
    if (this.everReady) return () => {};
    this.everReadyListeners.add(listener);
    return () => { this.everReadyListeners.delete(listener); };
  };
  mount() { this.mounted = true; this.schedule(); return () => { this.mounted = false; this.cancel(); }; }
  reset() {
    this.cancel();
    const wasReady = this.ready;
    this.ready = false;
    if (wasReady) {
      for (const listener of this.listeners) listener();
    }
    this.schedule();
  }
  hold() {
    const token = Symbol();
    this.pending.add(token);
    this.cancel();
    return () => { this.pending.delete(token); this.schedule(); };
  }
  private cancel() {
    if (this.frame !== undefined) cancelAnimationFrame(this.frame);
    this.frame = undefined;
  }
  private schedule() {
    this.cancel();
    if (this.ready || !this.mounted || this.pending.size) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = requestAnimationFrame(() => {
        this.frame = undefined;
        if (!this.mounted || this.pending.size) return;
        this.ready = true;
        performance.mark?.('ui:primary:ready');
        for (const listener of this.listeners) listener();
        if (!this.everReady) {
          this.everReady = true;
          for (const listener of this.everReadyListeners) listener();
          this.everReadyListeners.clear();
        }
      });
    });
  }
}

const ReadinessContext = createContext<ContentReadiness | null>(null);
const PrimaryRegion = createContext(false);
const subscribeNothing = () => () => {};
const alreadyReady = () => true;

/** Changing navigation resets scheduling without remounting editors or their buffers,
 *  and without churning context identity for already-latched chrome consumers. */
export function PrimaryContentProvider({ navigationKey, children }: { navigationKey?: string; children: ReactNode }) {
  const [readiness] = useState(() => new ContentReadiness());
  const prevKey = useMemo(() => ({ current: navigationKey }), []);
  useLayoutEffect(() => readiness.mount(), [readiness]);
  useLayoutEffect(() => {
    if (navigationKey === undefined || prevKey.current === navigationKey) return;
    prevKey.current = navigationKey;
    readiness.reset();
  }, [navigationKey, prevKey, readiness]);
  return <ReadinessContext.Provider value={readiness}>{children}</ReadinessContext.Provider>;
}

/** Notify the enclosing PrimaryContentProvider of a navigation key change from a leaf,
 *  so the provider's parent does not need to subscribe to router location. */
export function usePrimaryContentNavigationReset(navigationKey: string): void {
  const readiness = useContext(ReadinessContext);
  const prevKey = useMemo(() => ({ current: navigationKey }), []);
  useLayoutEffect(() => {
    if (prevKey.current === navigationKey) return;
    prevKey.current = navigationKey;
    readiness?.reset();
  }, [navigationKey, prevKey, readiness]);
}

export function PrimaryContentRegion({ active = true, children }: { active?: boolean; children: ReactNode }) {
  return <PrimaryRegion.Provider value={active}>{children}</PrimaryRegion.Provider>;
}

export function usePrimaryContentReady(): boolean {
  const readiness = useContext(ReadinessContext);
  return useSyncExternalStore(readiness?.subscribe ?? subscribeNothing, readiness?.getSnapshot ?? alreadyReady, alreadyReady);
}

/** Latches true once primary content has painted at least once, so global chrome
 *  subscriptions do not churn on subsequent tab switches. */
export function useAfterPrimaryContent(): boolean {
  const readiness = useContext(ReadinessContext);
  return useSyncExternalStore(
    readiness?.subscribeEverReady ?? subscribeNothing,
    readiness?.getEverReadySnapshot ?? alreadyReady,
    alreadyReady,
  );
}

/** Only identity/ref/content reads in the selected content region participate. */
export function usePrimaryContentPending(pending: boolean): void {
  const readiness = useContext(ReadinessContext);
  const primary = useContext(PrimaryRegion);
  useLayoutEffect(() => pending && primary ? readiness?.hold() : undefined, [pending, primary, readiness]);
}

/** Register a suspended primary component without imposing a new visual fallback. */
export function PrimaryContentFallback() {
  usePrimaryContentPending(true);
  return null;
}
