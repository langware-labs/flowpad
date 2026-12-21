import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Check, Globe } from 'lucide-react';
import type { DataSource } from '@sdk';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { BrowserCard, type BrowserCardAction, HEALTH_DOT } from '@src/components/browser/BrowserCard';
import { browserChoices, browserLine, DEFAULT_BROWSER, healthOf } from './channel-browser';
import { useChannelBrowsers } from './use-channel-browser';

/** The browser a channel reads through, as ONE icon on the channel's row: its dot says the status at a glance
 *  (green connected, grey not running, red a problem), its hover says it in words, and a click opens the
 *  browser's card — the details, and the action the state calls for. */
export function ChannelBrowserIcon({
  source,
  signInUrl,
  onChanged,
}: {
  source: DataSource;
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
  if (!line) return null;
  const health = healthOf(line);
  const row = status?.browsers.find((b) => b.id === line.browser) ?? null;

  const run = (title: string, work: () => Promise<void>) => async () => {
    setBusy(true);
    try {
      await work();
    } catch (error) {
      notify.error({ title, message: error instanceof Error ? error.message : String(error) });
    } finally {
      setBusy(false);
    }
  };
  const open = (opts: { setup?: boolean; url?: string; front?: boolean }) =>
    run(t`Could not open ${line.name}`, async () => {
      if (!project || !line.browser) return;
      const done = await project.openBrowser(line.browser, !!opts.setup, opts.url ?? '', opts.front ?? true);
      // A browser set up in a Flowpad tab answers with its setup page: open it there, as the footer does.
      if (done.url) navigation.openDock(DockPointer.forWebUrl(done.url));
      refresh();
    });
  const pick = (browser: string) => {
    setListing(false);
    void run(t`Could not change the browser`, async () => {
      source.config = { ...(source.config ?? {}), browser };
      await source.save();
      onChanged();
    })();
  };

  const change: BrowserCardAction = { label: t`Change browser`, run: () => setListing((v) => !v), testid: 'browser-card-change' };
  const first: BrowserCardAction | null = {
    // The channel's own page: shown where it is open, opened only when it is not — never a second one.
    open: { label: t`Show tab`, run: open({ url: signInUrl }), testid: 'browser-card-show' },
    setup: { label: t`Set up`, run: open({ setup: true }), testid: 'browser-card-setup' },
    sign_in: { label: t`Sign in`, run: open({ url: signInUrl }), testid: 'browser-card-sign-in' },
    pick: null,
  }[line.problem ? line.verb : 'open'];
  // Not running: start it without taking the person's focus.
  const action = line.problem === 'not_connected' ? { label: t`Open`, run: open({ front: false }), testid: 'browser-card-open' } : first;
  const actions = [...(action ? [{ ...action, primary: true, busy }] : []), change];

  const usedWords =
    health === 'error' ? line.status : source.health === 'ok' ? t`signed in` : health === 'connected' ? t`not read yet` : t`waiting`;
  const statusText = health === 'connected' ? t`Connected` : health === 'disconnected' ? t`Not running` : line.status;
  const selectedName = status?.browsers.find((b) => b.id === status.selected)?.name;
  const choices = [
    { id: DEFAULT_BROWSER, name: selectedName ? t`Default · ${selectedName}` : t`Default`, on: line.isDefault },
    ...browserChoices(status).map((b) => ({ id: b.id, name: b.name, on: !line.isDefault && b.id === line.browser })),
  ];
  const hover = health === 'connected' ? t`Browser: ${line.name}, connected` : `${t`Browser`}: ${statusText}`;

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          title={hover}
          aria-label={hover}
          className="relative shrink-0 rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
          data-testid="channel-browser"
          data-health={health}
        >
          <Globe className="size-3.5" aria-hidden="true" />
          <span className={cn('absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full ring-2 ring-background', HEALTH_DOT[health])} />
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-auto p-3">
        <BrowserCard
          name={line.name}
          row={row}
          health={health}
          statusText={statusText}
          tabs={line.browser && status?.tabs ? (status.tabs[line.browser] ?? null) : null}
          uses={[{ name: source.name || source.provider, words: usedWords, ok: health !== 'error' }]}
          actions={actions}
        >
          {listing && (
            <div className="mt-2 rounded-md border border-border bg-popover py-1" data-testid="channel-browser-list">
              {choices.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => pick(c.id)}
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
        </BrowserCard>
      </PopoverContent>
    </Popover>
  );
}
