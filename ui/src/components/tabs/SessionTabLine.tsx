import { useCallback, useEffect, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import type { AgenticProcess, SessionBrowserTabs } from '@sdk';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import {
  BrowserLineView,
  type BrowserLineAction,
  type BrowserLineOption,
} from '@src/components/data-sources/BrowserLineView';
import type { BrowserDot } from '@src/components/data-sources/channel-browser';
import { useBrowserTabById, useChannelBrowsers } from '@src/components/data-sources/use-channel-browser';

/** The browser tab a session works in, as one line of its tab card: the browser's name (a click lists its
 *  tabs: New tab, the open ones — another owner's greyed —, Remove), the tab's site as a link that shows
 *  it, its status, and a button only when there is no tab to show (Add tab, Open).
 *  Nothing here brings the browser forward except that link. */
export function SessionTabLine({ process, bare = false }: { process: AgenticProcess; bare?: boolean }) {
  const { t } = useLingui();
  const { status, project, refresh } = useChannelBrowsers(process.id);
  const [tabs, setTabs] = useState<SessionBrowserTabs | null>(null);
  const [listing, setListing] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => void process.browserTabs().then(setTabs, () => setTabs(null)), [process]);
  // Read again when the session's tab changes (from anywhere).
  useEffect(load, [load, process.browser_tab]);
  const toggle = () => {
    if (!listing) load(); // the list shows the tabs open now
    setListing(!listing);
  };

  const browser = tabs?.browser ?? '';
  const tab = useBrowserTabById(process.browser_tab);
  const row = status?.browsers.find((b) => b.id === browser);
  if (!browser || !row) return null;
  // Flowpad's own browser that is not running (the person's own browsers are reached by their worker).
  // A reported failure is said with its reason: Failing when the browser itself is not working, a Warning
  // when its window runs and only a page failed (the backend keeps that one connected, with its error).
  const failing = row.state === 'failing';
  const stopped = row.owner === 'flowpad' && row.state !== 'connected';

  const run = (title: string, work: () => Promise<unknown>) => {
    setBusy(true);
    setListing(false);
    void work()
      .catch((error: unknown) =>
        notify.error({ title, message: errorMessage(error, title) }),
      )
      .finally(() => {
        setBusy(false);
        load();
        refresh();
      });
  };
  const give = (choice: Parameters<AgenticProcess['useTab']>[0]) =>
    run(t`Could not change the session's tab`, () => process.useTab(choice));
  const show = () =>
    run(t`Could not show the tab`, async () => {
      if (project && tab) await project.openBrowser(browser, false, tab.url ?? '', true, tab.target ?? '');
    });

  let dot: BrowserDot = 'off';
  let word = t`No tab`;
  let link: BrowserLineAction | undefined;
  let button: BrowserLineAction = { label: t`Add tab`, run: toggle };
  if (stopped) {
    dot = failing ? 'warn' : 'off';
    word = failing ? (row.error ? t`Failing · ${row.error}` : t`Failing`) : t`Not running`;
    button = {
      label: t`Open`,
      run: () => run(t`Could not open ${row.name}`, async () => project?.openBrowser(browser, false, '', failing)),
    };
  } else if (tab) {
    const site = tab.site || (tabs?.tabs.find((p) => p.target === tab.target)?.host ?? '');
    const ready = tab.state === 'ready';
    dot = ready ? 'connected' : 'off';
    word = ready ? t`Ready` : tab.detail || t`Opening the tab`;
    link = { label: site || t`New tab`, title: t`Show tab`, run: show };
  }
  if (!stopped && !failing && row.error) {
    dot = 'warn';
    word = t`Warning · ${row.error}`;
  }

  const options: BrowserLineOption[] = [
    { id: 'new', name: t`New tab`, pick: () => give({ newUrl: '' }) },
    ...(tabs?.tabs ?? []).map((p) => ({
      id: p.target,
      name: p.owner_name
        ? t`${p.title || p.host} · used by ${p.owner_name}`
        : [p.title, p.host].filter(Boolean).join(' · ') || p.url,
      on: p.mine && p.target === tab?.target,
      off: Boolean(p.owner_name),
      pick: () => give({ target: p.target }),
    })),
    ...(tab ? [{ id: 'remove', name: t`Remove the tab from this session`, pick: () => give({}) }] : []),
  ];

  return (
    // A press inside the tab card would close it (Radix): the card's own buttons stop it the same way.
    <div onPointerDown={(e) => e.stopPropagation()}>
      <BrowserLineView
        testId="session-tab"
        className={bare ? '' : 'border-t border-border pt-1.5'}
        title={
          row.error
            ? row.error
            : t`${row.name}: the browser this session works in. Click to change.`
        }
        name={row.name}
        dot={dot}
        word={word}
        onName={toggle}
        link={link}
        button={link ? undefined : button}
        busy={busy}
        options={listing ? options : null}
      />
    </div>
  );
}
