import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Check, Globe, TriangleAlert } from 'lucide-react';
import type { DataSource } from '@sdk';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { browserChoices, browserLine, DEFAULT_BROWSER } from './channel-browser';
import { useChannelBrowsers } from './use-channel-browser';

/** The browser a channel reads through, under its name on the channel row: "🌐 Chrome debug · default",
 *  or the problem with its one fix ("⚠ Chrome debug not connected · Open"). A click on a working line —
 *  or a fix that is "Pick browser" — opens the list under it: Default first, then the browsers that can
 *  be used now. A pick is saved on the source and read at once. */
export function ChannelBrowserLine({
  source,
  signInUrl,
  onChanged,
}: {
  source: DataSource;
  /** Where a person signs in to this channel (`DriverOffer.sign_in_url`). */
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
  if (!line) return null;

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
  const open = (setup: boolean, url = '') =>
    project && line.browser
      ? run(t`Could not open ${line.name}`, async () => {
          const done = await project.openBrowser(line.browser, setup, url);
          // A browser set up in a Flowpad tab answers with its setup page: open it there, as the footer does.
          if (done.url) navigation.openDock(DockPointer.forWebUrl(done.url));
          refresh();
        })
      : undefined;
  const act = {
    open: () => void open(false),
    setup: () => void open(true),
    sign_in: () => void open(false, signInUrl),
    pick: () => setListing((v) => !v),
  }[line.verb];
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
    // Default first, as the form lists it (the source's own choices): named by the selected browser when there is one.
    { id: DEFAULT_BROWSER, name: selectedName ? t`Default · ${selectedName}` : t`Default`, on: line.isDefault },
    ...browserChoices(status).map((b) => ({ id: b.id, name: b.name, on: !line.isDefault && b.id === line.browser })),
  ];
  const Icon = line.problem ? TriangleAlert : Globe;
  return (
    <>
      <button
        type="button"
        onClick={act}
        disabled={busy}
        title={line.title}
        className={cn(
          'block w-full text-left text-[11px] leading-snug underline decoration-dotted underline-offset-2 hover:decoration-solid disabled:opacity-60',
          line.problem ? 'text-amber-600 dark:text-amber-500' : 'text-muted-foreground',
        )}
        data-testid="channel-browser"
        data-problem={line.problem ?? undefined}
      >
        <Icon className="me-1 inline size-3 align-[-2px]" aria-hidden="true" />
        {line.text}
      </button>
      {listing && (
        <div className="mt-1 rounded-md border border-border bg-popover py-1" data-testid="channel-browser-list">
          {choices.map((c) => (
            <button
              key={c.id}
              type="button"
              onClick={() => void pick(c.id)}
              className="flex w-full items-start gap-1.5 px-2 py-1 text-start text-[12px] leading-snug hover:bg-accent"
              data-testid="channel-browser-option"
              data-browser={c.id}
            >
              <Check className={cn('mt-0.5 size-3.5 shrink-0', c.on ? 'opacity-100' : 'opacity-0')} aria-hidden="true" />
              <span className="min-w-0 break-words">{c.name}</span>
            </button>
          ))}
        </div>
      )}
    </>
  );
}
