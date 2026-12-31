import { Trans, useLingui } from '@lingui/react/macro';
import { pageAccess, type OpenedPage } from '@sdk/apps/page-access';
import { probePageKey, vouchedContext } from './probe-page-key';
import { PageAllowCard } from './PageAllowCard';
import { STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { type ReactNode, useCallback, useEffect, useState } from 'react';

/** What a page was opened about, as its state key says (`flow_sdk/schema/data_spec/page_state_spec.py`). */
export type PageContext = Record<string, string>;

type Access = { status: 'checking' } | { status: 'ok'; context: PageContext } | { status: 'ask' } | { status: 'offline' };

/**
 * Whether the page this dock names may run: the local server asks for a key (`enforced`) and the dock
 * carries one it minted. A server that asks for none lets everything run; a key the server does not know
 * — expired, or from another computer — asks like no key at all. A key already vouched for answers at once.
 * The answer is kept with its key: the last page's yes never lets the next page start.
 */
function usePageAccess(dockKey: string | undefined, enabled: boolean): Access {
  const [answer, setAnswer] = useState<{ key: string | undefined; access: Access } | null>(null);
  useEffect(() => {
    // No dock: the gate runs its page as is, so there is nothing to ask the server.
    if (!enabled || vouchedContext(dockKey)) return;
    let live = true;
    const settle = (access: Access) => live && setAnswer({ key: dockKey, access });
    void probePageKey(dockKey)
      .then(({ enforced, probed }) =>
        settle(enforced && !probed ? { status: 'ask' } : { status: 'ok', context: probed?.context ?? {} }),
      )
      // A server that is not running answers nothing: the page loads without a context (the SDK's client shows
      // its small closeable offline tag). A server that answers wrongly fails closed.
      .catch((error: { isServiceUnavailable?: boolean }) =>
        settle({ status: error?.isServiceUnavailable ? 'offline' : 'ask' }),
      );
    return () => {
      live = false;
      setAnswer(null); // coming back to this key asks again
    };
  }, [dockKey, enabled]);

  const context = vouchedContext(dockKey);
  if (context) return { status: 'ok', context };
  return answer && answer.key === dockKey ? answer.access : { status: 'checking' };
}

/**
 * Runs a page only on a dock that carries a key the local server knows. Every navigation made inside the
 * app carries the app's own key (`NavigationActions.openDock`) and a page an agent opened carries the one
 * it minted, so both open straight away. A link from outside carries none, so THIS asks the user first —
 * in the page's own place, before anything of it mounts, and never as a toast. Allow gives the page a key of
 * its own and writes it into the address, so a reload keeps it. An Always is remembered by the app the page is, on
 * the server: a folder app's until it is removed, a page's own for as long as the file says what it says now
 * (`page_access.open_page`).
 */
export function PageAllowGate({
  title,
  path,
  children,
}: {
  title: string;
  /** The file's path on this computer. */
  path: string;
  children: (page: { stateKey: string | undefined; context: PageContext }) => ReactNode;
}) {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const dockKey = currentDock?.options?.[STATE_KEY_PARAM];
  const [denied, setDenied] = useState(false);
  /** The person is asked; `app`: the app whose folder the page is in, '' for a page of its own. */
  const [asks, setAsks] = useState<Pick<OpenedPage, 'app' | 'lasts'> | null>(null);
  const access = usePageAccess(dockKey, !!currentDock);

  const open = useCallback(
    async (allow?: 'once' | 'always') => {
      const { key, app, lasts } = await pageAccess.open(path, allow);
      if (key && currentDock) navigation.replaceDock(currentDock.withOption(STATE_KEY_PARAM, key), allow && { actor: 'user' });
      return key ? null : { app, lasts };
    },
    [currentDock, navigation, path],
  );

  // A page that was let in for good opens without asking; whatever goes wrong, the person is asked.
  const askable = access.status === 'ask';
  useEffect(() => {
    if (!askable) return;
    let live = true;
    void open()
      .catch(() => ({ app: '', lasts: 'change' as const }))
      .then((ask) => live && setAsks(ask));
    return () => {
      live = false;
      setAsks(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- asked once per file, not per redraw of its dock
  }, [askable, path]);

  if (!currentDock) return <>{children({ stateKey: dockKey, context: {} })}</>;
  if (access.status === 'ok' || access.status === 'offline') return <>{children({ stateKey: dockKey, context: access.status === 'ok' ? access.context : {} })}</>;
  if (!askable || !asks) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">{t`Loading preview…`}</div>
    );
  }
  return (
    <PageAllowCard
      title={<Trans>Allow “{title}” to run in Flowpad?</Trans>}
      onAllow={() => open('once')}
      onAlways={() => open('always')}
      always={asks.app ? <Trans>Always allow “{asks.app}”</Trans> : undefined}
      onDeny={denied ? undefined : () => setDenied(true)}
    >
      <p>
        {denied ? (
          <Trans>It has not run. A page can read and change what Flowpad holds, so run only pages you trust.</Trans>
        ) : (
          <Trans>
            This page was opened by a link, not by Flowpad. Once it runs it can read and change what Flowpad holds,
            so allow it only if you trust where it came from.
          </Trans>
        )}
      </p>
      {!denied && (
        <p>
          {asks.lasts === 'change' ? (
            <Trans>Always lasts until its file changes.</Trans>
          ) : (
            <Trans>It is a page of “{asks.app}”. Always lasts until you remove it in App access.</Trans>
          )}
        </p>
      )}
    </PageAllowCard>
  );
}
