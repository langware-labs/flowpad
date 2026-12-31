import { tabManager } from '@sdk';
import { appPool, type RuntimePoolSnapshot, type PooledAppProps } from '@src/components/terminal/terminal-pool';
import { AppDisplayViewer } from '@src/pages/flow-page/app-display-viewer';
import { useOpenTabHashes } from '@src/tabs/use-tab-manager';
import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';

/**
 * Owns every app view for the life of its TAB (docs/navigation/dock-loading.md, I6) — the app
 * counterpart of `TerminalPool`, mounted beside it above every layout. Each view renders through
 * a portal into the pool's container for its key (`appViewKey`); `AppSlot` lends it a place on
 * screen. When the tab that showed a view closes, the view goes, and with it its frame (`PersistentIframe`).
 */
export function AppPool() {
  const snapshot = useSyncExternalStore(appPool.subscribe, appPool.getSnapshot, appPool.getSnapshot);
  const parkingRef = useCallback((el: HTMLDivElement | null) => {
    el?.setAttribute('inert', '');
    appPool.setParking(el);
  }, []);
  return (
    <>
      <div
        ref={parkingRef}
        data-testid="app-pool-parking"
        aria-hidden
        style={{ position: 'fixed', inset: 0, overflow: 'hidden', display: 'none', pointerEvents: 'none' }}
      />
      {snapshot.mounted.size > 0 && <PooledApps snapshot={snapshot} />}
    </>
  );
}

function PooledApps({ snapshot }: { snapshot: RuntimePoolSnapshot<PooledAppProps> }) {
  const openTabs = useOpenTabHashes();

  // A closed tab's views go with it. Only once the store is loaded: an empty list before
  // hydration is not "every tab closed".
  useEffect(() => {
    if (!tabManager.isHydrated()) return;
    const live = new Set([...snapshot.props].filter(([, p]) => openTabs.has(p.tabHash)).map(([key]) => key));
    appPool.retain(live);
  }, [openTabs, snapshot.props]);

  return (
    <>
      {[...snapshot.mounted].map((key) => {
        const props = snapshot.props.get(key);
        if (!props) return null;
        return createPortal(
          <AppDisplayViewer key={key} {...props.viewer} tabHash={props.tabHash} active={snapshot.shown.has(key)} />,
          appPool.container(key),
          key,
        );
      })}
    </>
  );
}
