import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';

/** A render/paint barrier for the first paint, not a timer or an all-assets-ready promise. Latches: a later
 *  navigation never takes `ready` back, it only tells `onNavigated` listeners once its page has painted. */
export class ContentReadiness {
  private pending = new Set<symbol>();
  private listeners = new Set<() => void>();
  private navigatedListeners = new Set<() => void>();
  private navigating = false;
  private ready = false;
  private frame: number | undefined;
  private mounted = false;

  getSnapshot = () => this.ready;
  subscribe = (listener: () => void) => {
    if (this.ready) return () => {};
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  onNavigated = (listener: () => void) => {
    this.navigatedListeners.add(listener);
    return () => { this.navigatedListeners.delete(listener); };
  };
  /** A navigation committed. Before the first paint there is nothing to add: that paint starts everything. */
  navigated() {
    if (!this.ready) return;
    this.navigating = true;
    this.schedule();
  }
  mount() { this.mounted = true; this.schedule(); return () => { this.mounted = false; this.cancel(); }; }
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
    if ((this.ready && !this.navigating) || !this.mounted || this.pending.size) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = requestAnimationFrame(() => {
        this.frame = undefined;
        if (!this.mounted || this.pending.size) return;
        if (this.ready) {
          this.navigating = false;
          for (const listener of [...this.navigatedListeners]) listener();
          return;
        }
        this.ready = true;
        performance.mark?.('ui:primary:ready');
        for (const listener of this.listeners) listener();
        this.listeners.clear();
      });
    });
  }
}

const ReadinessContext = createContext<ContentReadiness | null>(null);
const PrimaryRegion = createContext(false);
const subscribeNothing = () => () => {};
const alreadyReady = () => true;

/** One readiness store for the life of the app; a route change does not re-arm it. */
export function PrimaryContentProvider({ children }: { children: ReactNode }) {
  const [readiness] = useState(() => new ContentReadiness());
  useLayoutEffect(() => readiness.mount(), [readiness]);
  return <ReadinessContext.Provider value={readiness}>{children}</ReadinessContext.Provider>;
}

/** Tells the provider that the app navigated. A leaf, so that a route change re-renders only it. */
export function PrimaryContentNavigation({ navigationKey }: { navigationKey: string }) {
  const readiness = useContext(ReadinessContext);
  const shown = useRef(navigationKey);
  useLayoutEffect(() => {
    if (shown.current === navigationKey) return;
    shown.current = navigationKey;
    readiness?.navigated();
  }, [navigationKey, readiness]);
  return null;
}

/**
 * Runs `callback` each time the user has navigated and the new page has painted: where a background read that FAILED
 * asks again. It re-renders nobody by itself; a read that succeeded has nothing to do here.
 */
export function useAfterNavigation(callback: () => void): void {
  const readiness = useContext(ReadinessContext);
  const latest = useRef(callback);
  useLayoutEffect(() => { latest.current = callback; });
  useEffect(() => readiness?.onNavigated(() => latest.current()), [readiness]);
}

export function PrimaryContentRegion({ active = true, children }: { active?: boolean; children: ReactNode }) {
  return <PrimaryRegion.Provider value={active}>{children}</PrimaryRegion.Provider>;
}

/** True once primary content has painted, and from then on. */
export function useAfterPrimaryContent(): boolean {
  const readiness = useContext(ReadinessContext);
  return useSyncExternalStore(
    readiness?.subscribe ?? subscribeNothing,
    readiness?.getSnapshot ?? alreadyReady,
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
