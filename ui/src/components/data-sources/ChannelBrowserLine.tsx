import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Check, Globe } from 'lucide-react';
import type { DataSource } from '@sdk';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import {
  type BrowserAction,
  browserChoices,
  browserLine,
  DEFAULT_BROWSER,
  DOT_CLASS,
  lineState,
} from './channel-browser';
import { useBrowserTab, useChannelBrowsers } from './use-channel-browser';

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
      notify.error({ title, message: error instanceof Error ? error.message : String(error) });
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
    <div className="px-3 pb-2 ps-9 text-[11px]" data-testid="channel-browser" data-dot={dot} data-action={action}>
      <div className="flex items-center gap-2" title={line.title}>
        <Globe className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="min-w-0 flex-1">
          <button
            type="button"
            onClick={() => setListing((v) => !v)}
            className="block max-w-full truncate text-left text-foreground hover:underline"
            data-testid="channel-browser-name"
          >
            {line.name}
          </button>
          <span
            className={cn('flex items-center gap-1', dot === 'warn' ? 'text-amber-600' : 'text-muted-foreground')}
            data-testid="channel-browser-status"
          >
            <span className={cn('inline-block size-1.5 rounded-full', DOT_CLASS[dot])} />
            {word}
          </span>
        </span>
        <button
          type="button"
          onClick={button.run}
          disabled={busy}
          className="shrink-0 rounded-md border border-border px-2 py-0.5 text-[11px] hover:bg-accent disabled:opacity-60"
          data-testid="channel-browser-action"
        >
          {button.label}
        </button>
      </div>
      {listing && (
        <div className="mt-1 rounded-md border border-border bg-popover py-1" data-testid="channel-browser-list">
          {choices.map((c) => (
            <button
              key={c.id}
              type="button"
              onClick={() => pick(c.id)}
              className="flex w-full items-start gap-1.5 px-2 py-1 text-start text-[12px] leading-snug hover:bg-accent"
              data-testid="channel-browser-option"
              data-browser={c.id}
            >
              <Check
                className={cn('mt-0.5 size-3.5 shrink-0', c.on ? 'opacity-100' : 'opacity-0')}
                aria-hidden="true"
              />
              <span className="min-w-0 break-words">{c.name}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
