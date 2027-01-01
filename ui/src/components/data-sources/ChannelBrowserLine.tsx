import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import type { DataSource } from '@sdk';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { type BrowserAction, browserChoices, browserLine, DEFAULT_BROWSER, lineState } from './channel-browser';
import { useBrowserTab, useChannelBrowsers } from './use-channel-browser';
import { BrowserLineView } from './BrowserLineView';

/** The browser a channel reads through, as one line under the channel's row: the browser's name (a click
 *  changes it), its status as a dot and a word, and the one button its state calls for — Show tab when it
 *  works, else the fix (Set up, Open, Sign in, Pick browser). */
export function ChannelBrowserLine({
  source,
  channel,
  signInUrl,
  onChanged,
}: {
  source: DataSource;
  /** The channel's name as people say it ("WhatsApp"): "Signed out of WhatsApp". */
  channel: string;
  /** Where a person signs in to this channel (`DriverOffer.sign_in_url`): the channel's site. */
  signInUrl: string;
  /** After a pick: read the channel now, on its new browser. */
  onChanged: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { status, project, refresh } = useChannelBrowsers();
  const [listing, setListing] = useState(false);
  const [busy, setBusy] = useState(false);
  const line = browserLine(source, status);
  // The channel's own tab in that browser, when a run has opened one: its state and the tab Show tab shows.
  const tab = useBrowserTab(line?.browser ?? '', `${source.type}-${source.id}`);
  if (!line) return null;
  const { dot, word, action } = lineState(line, channel, tab);

  const run = async (title: string, work: () => Promise<void>) => {
    setBusy(true);
    try {
      await work();
    } catch (error) {
      notify.error({ title, message: errorMessage(error, title) });
    } finally {
      setBusy(false);
    }
  };
  // `front`: Open starts a browser that is not running without taking the person's focus; the others show it.
  const open = (setup: boolean, url: string, front: boolean) =>
    run(t`Could not open ${line.name}`, async () => {
      if (!project || !line.browser) return;
      const done = await project.openBrowser(line.browser, setup, url, front, tab?.target ?? '');
      // A browser set up in a Flowpad tab answers with its setup page: open it there, as the footer does.
      if (done.url) navigation.openDock(DockPointer.forWebUrl(done.url));
      refresh();
    });
  const buttons: Record<BrowserAction, { label: string; run: () => void }> = {
    // The channel's own page: shown where it is open, opened only when it is not — never a second one.
    show: { label: t`Show tab`, run: () => void open(false, signInUrl, true) },
    open: { label: t`Open`, run: () => void open(false, '', false) },
    setup: { label: t`Set up`, run: () => void open(true, '', true) },
    sign_in: { label: t`Sign in`, run: () => void open(false, signInUrl, true) },
    pick: { label: t`Pick browser`, run: () => setListing((v) => !v) },
  };
  const button = buttons[action];
  const pick = (browser: string) => {
    setListing(false);
    void run(t`Could not change the browser`, async () => {
      source.config = { ...(source.config ?? {}), browser };
      await source.save();
      onChanged();
    });
  };
  const selectedName = status?.browsers.find((b) => b.id === status.selected)?.name;
  const choices = [
    { id: DEFAULT_BROWSER, name: selectedName ? t`Default · ${selectedName}` : t`Default`, on: line.isDefault },
    ...browserChoices(status).map((b) => ({ id: b.id, name: b.name, on: !line.isDefault && b.id === line.browser })),
  ];

  return (
    <BrowserLineView
      testId="channel-browser"
      className="px-3 pb-2 ps-9"
      title={line.title}
      name={line.name}
      dot={dot}
      word={word}
      action={action}
      onName={() => setListing((v) => !v)}
      button={button}
      busy={busy}
      options={listing ? choices.map((c) => ({ ...c, pick: () => pick(c.id) })) : null}
    />
  );
}
