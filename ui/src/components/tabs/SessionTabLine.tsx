import { useCallback, useEffect, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import type { AgenticProcess, SessionBrowserTabs } from '@sdk';
import { notify } from '@src/notifications';
import { BrowserLineView, type BrowserLineOption } from '@src/components/data-sources/BrowserLineView';
import type { BrowserDot } from '@src/components/data-sources/channel-browser';
import { useBrowserTabById, useChannelBrowsers } from '@src/components/data-sources/use-channel-browser';

/** The browser tab a session works in, as one line of its tab card: the browser's name (a click lists its
 *  tabs: New tab, the open ones — another owner's greyed —, Remove), the tab's status, and one button.
 *  Nothing here brings the browser forward except Show tab. */
export function SessionTabLine({ process }: { process: AgenticProcess }) {
  const { t } = useLingui();
  const { status, project, refresh } = useChannelBrowsers();
  const [tabs, setTabs] = useState<SessionBrowserTabs | null>(null);
  const [listing, setListing] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => void process.browserTabs().then(setTabs, () => setTabs(null)), [process]);
  useEffect(load, [load]);

  const browser = tabs?.browser ?? '';
  const tab = useBrowserTabById(process.browser_tab);
  const row = status?.browsers.find((b) => b.id === browser);
  if (!browser || !row) return null;
  // Flowpad's own browser that is not running (the person's own browsers are reached by their worker).
  // A session's reported failure is said as itself (its reason on hover), not as a stopped window.
  const failing = row.state === 'failing';
  const stopped = row.owner === 'flowpad' && row.state !== 'connected';

  const run = (title: string, work: () => Promise<unknown>) => {
    setBusy(true);
    setListing(false);
    void work()
      .catch((error: unknown) =>
        notify.error({ title, message: error instanceof Error ? error.message : String(error) }),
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
  let button = { label: t`Add tab`, run: () => setListing((v) => !v) };
  if (stopped) {
    dot = failing ? 'warn' : 'off';
    word = failing ? t`Failing` : t`Not running`;
    button = {
      label: t`Open`,
      run: () => run(t`Could not open ${row.name}`, async () => project?.openBrowser(browser, false, '', failing)),
    };
  } else if (tab) {
    const site = tab.site || (tabs?.tabs.find((p) => p.target === tab.target)?.host ?? '');
    const ready = tab.state === 'ready';
    dot = ready ? 'connected' : 'off';
    word = !ready ? tab.detail || t`Opening the tab` : site ? t`${site} · Ready` : t`Ready`;
    button = { label: t`Show tab`, run: show };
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
        className="border-t border-border pt-1.5"
        title={
          failing && row.error
            ? row.error
            : t`${row.name}: the browser this session works in. Click to change.`
        }
        name={row.name}
        dot={dot}
        word={word}
        onName={() => setListing((v) => !v)}
        button={{ ...button, busy }}
        options={listing ? options : null}
      />
    </div>
  );
}
