import { useCallback, useEffect, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { hasWorker, NO_BROWSER, type AgenticProcess, type SessionBrowserTabs } from '@sdk';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import {
  BrowserLineView,
  type BrowserLineAction,
  type BrowserLineOption,
} from '@src/components/data-sources/BrowserLineView';
import type { BrowserDot } from '@src/components/data-sources/channel-browser';
import { useBrowserTabById, useChannelBrowsers } from '@src/components/data-sources/use-channel-browser';

/** The browser a session works in, as one line of its tab card: the browser's name (a click lists the browsers
 *  it can move to and its tabs, another owner's greyed, each with its Remove), the tab's site as a link that
 *  shows it, its status, a refresh that reads the tab again (and opens it again when it was closed), and a button
 *  only when something is left to do (Add tab, Open, Restart, Pick browser).
 *  A move opens the tab's page in the new browser; the running worker follows once it is restarted. */
export function SessionTabLine({ process, bare = false }: { process: AgenticProcess; bare?: boolean }) {
  const { t } = useLingui();
  const { status, project, refresh } = useChannelBrowsers(process.id);
  const [tabs, setTabs] = useState<SessionBrowserTabs | null>(null);
  const [listing, setListing] = useState(false);
  /** What is being done, in words ('' = nothing to say); null = nothing. */
  const [busy, setBusy] = useState<string | null>(null);
  const load = useCallback(() => process.browserTabs().then(setTabs, () => setTabs(null)), [process]);
  // Read again when the session's browser or tab changes (from anywhere).
  const choice = process.context_data?.browser;
  useEffect(() => void load(), [load, process.browser_tab, choice]);
  const toggle = () => {
    if (!listing) void load(); // the list shows the tabs open now
    setListing(!listing);
  };

  const browser = tabs?.browser ?? '';
  const tab = useBrowserTabById(process.browser_tab);
  const row = status?.browsers.find((b) => b.id === browser);
  const removed = tabs?.browser === '' && choice === NO_BROWSER;
  if (!row && !removed) return null;
  // Flowpad's own browser that is not running (the person's own browsers are reached by their worker).
  // A reported failure is said with its reason: Failing when the browser itself is not working, a Warning
  // when its window runs and only a page failed (the backend keeps that one connected, with its error).
  const failing = row?.state === 'failing';
  const stopped = row?.owner === 'flowpad' && row.state !== 'connected';
  const name = row?.name ?? t`No browser`;

  const run = (title: string, work: () => Promise<unknown>, doing = '') => {
    setBusy(doing);
    setListing(false);
    void work()
      .catch((error: unknown) =>
        notify.error({ title, message: errorMessage(error, title) }),
      )
      .then(load) // done only once the card says what is there now
      .finally(() => {
        setBusy(null);
        refresh();
      });
  };
  const give = (choice: Parameters<AgenticProcess['useTab']>[0]) =>
    run(t`Could not change the session's tab`, () => process.useTab(choice));
  const move = (to: string) =>
    run(
      t`Could not change the browser`,
      async () => project?.selectBrowser(process.id, to),
      tab && to !== NO_BROWSER ? t`Opening the tab` : '',
    );
  const open = () => run(t`Could not open ${name}`, async () => project?.openBrowser(browser, false, '', failing));
  const show = () =>
    run(t`Could not show the tab`, async () => {
      if (project && tab) await project.openBrowser(browser, false, tab.url ?? '', true, tab.target ?? '');
    });

  let dot: BrowserDot = 'off';
  let word = t`No tab`;
  let link: BrowserLineAction | undefined;
  let button: BrowserLineAction | undefined = { label: t`Add tab`, run: toggle };
  if (removed) {
    word = t`Removed from this session`;
    button = { label: t`Pick browser`, run: toggle };
  } else if (stopped) {
    dot = failing ? 'warn' : 'off';
    word = failing ? (row.error ? t`Failing · ${row.error}` : t`Failing`) : t`Not running`;
    button = { label: t`Open`, run: open };
  } else if (tab) {
    const site = tabs?.tabs.find((p) => p.target === tab.target)?.host || tab.site; // where its page is now
    const ready = tab.state === 'ready';
    dot = ready ? 'connected' : 'off';
    word = ready ? t`Ready` : tab.detail || t`Opening the tab`;
    link = { label: site || t`New tab`, title: t`Show tab`, run: show };
    button = undefined;
  } else if (row?.owner === 'user') {
    button = { label: t`Open`, run: open }; // Flowpad opens no tab for the session in the person's own browser
  }
  if (!stopped && !failing && row?.error) {
    dot = 'warn';
    word = t`Warning · ${row.error}`;
  }
  if (hasWorker(process) && process.restart_required && process.restart_changes?.some((c) => c.field === 'browser')) {
    dot = 'warn';
    word = t`Restart to apply`;
    button = {
      label: t`Restart`,
      title: t`Start the session again; its conversation is kept`,
      run: () => run(t`Could not restart the session`, () => process.restart(), t`Restarting…`),
    };
  }
  // A tab in the person's own browser cannot be read from here.
  const refreshTab: BrowserLineAction | undefined =
    link && row?.owner === 'flowpad'
      ? {
          label: t`Refresh tab`,
          run: () => run(t`Could not refresh the tab`, () => process.refreshTab(), t`Checking…`),
        }
      : undefined;

  const [browserGroup, tabGroup] = [t`Browser`, t`Tab`];
  const options: BrowserLineOption[] = [
    ...(status?.browsers ?? [])
      .filter((b) => status?.choices.includes(b.id))
      .map((b) => ({
        id: b.id,
        name: b.name,
        group: browserGroup,
        on: b.id === browser,
        pick: () => (b.id === browser ? setListing(false) : move(b.id)),
      })),
    ...(removed
      ? []
      : [
          {
            id: 'remove-browser',
            name: t`Remove the browser from this session`,
            group: browserGroup,
            pick: () => move(NO_BROWSER),
          },
        ]),
    ...(row?.owner === 'flowpad'
      ? [{ id: 'new', name: t`New tab`, group: tabGroup, pick: () => give({ newUrl: '' }) }]
      : []),
    ...(tabs?.tabs ?? []).map((p) => ({
      id: p.target,
      group: tabGroup,
      name: p.owner_name
        ? t`${p.title || p.host} · used by ${p.owner_name}`
        : [p.title, p.host].filter(Boolean).join(' · ') || p.url,
      on: p.mine && p.target === tab?.target,
      off: Boolean(p.owner_name),
      pick: () => give({ target: p.target }),
    })),
    ...(tab
      ? [{ id: 'remove', name: t`Remove the tab from this session`, group: tabGroup, pick: () => give({}) }]
      : []),
  ];

  return (
    // A press inside the tab card would close it (Radix): the card's own buttons stop it the same way.
    <div onPointerDown={(e) => e.stopPropagation()}>
      <BrowserLineView
        testId="session-tab"
        className={bare ? '' : 'border-t border-border pt-1.5'}
        title={row?.error || t`${name}: the browser this session works in. Click to change.`}
        name={name}
        dot={dot}
        word={busy || word}
        onName={toggle}
        link={link}
        refresh={refreshTab}
        button={button}
        busy={busy !== null}
        options={listing ? options : null}
      />
    </div>
  );
}
