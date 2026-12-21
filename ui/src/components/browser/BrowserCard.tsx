import type { ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Globe } from 'lucide-react';
import type { IBrowser } from '@sdk';
import { cn } from '@src/lib/utils';

/** A browser at a glance: running and usable, not running, or something wrong. */
export type BrowserHealth = 'connected' | 'disconnected' | 'error';

export const HEALTH_DOT: Record<BrowserHealth, string> = {
  connected: 'bg-emerald-500',
  disconnected: 'bg-muted-foreground',
  error: 'bg-red-500',
};

export interface BrowserCardAction {
  label: string;
  run: () => void;
  primary?: boolean;
  busy?: boolean;
  testid: string;
}

export interface BrowserUse {
  /** What uses the browser (a channel's name). */
  name: string;
  /** How that use is doing, in a few words. */
  words: string;
  ok: boolean;
}

/** One browser instance: its name, status, profile, open tabs and what uses it, with the actions its state
 *  allows. It knows nothing of who opened it — a channel, the footer — so every surface shows the same card. */
export function BrowserCard({
  name,
  row,
  health,
  statusText,
  tabs,
  uses = [],
  actions,
  children,
}: {
  name: string;
  /** The browser's row in this computer's list; null when it is gone. */
  row: IBrowser | null;
  health: BrowserHealth;
  statusText: string;
  /** Its open pages; null when Flowpad cannot list them (a person's own profile). */
  tabs: { host: string; title: string }[] | null;
  uses?: BrowserUse[];
  actions: BrowserCardAction[];
  /** Under the actions (the list a "Change browser" opens). */
  children?: ReactNode;
}) {
  const { t } = useLingui();
  const profile = !row ? t`Not found` : row.owner === 'flowpad' ? t`Flowpad's own profile` : row.profile;
  const tabText = tabs === null ? '—' : tabs.length ? tabs.map((tab) => tab.title || tab.host).join(', ') : t`None`;
  return (
    <div className="w-80 text-xs" data-testid="browser-card" data-health={health}>
      <div className="mb-2 flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-muted-foreground">
        <Globe className="size-3.5" aria-hidden="true" />
        {t`Browser`}
      </div>
      <div className="mb-3 truncate text-sm font-medium" data-testid="browser-card-name">
        {name}
      </div>
      <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5">
        <span className="text-muted-foreground">{t`Status`}</span>
        <span className="inline-flex items-center gap-1.5" data-testid="browser-card-status">
          <span className={cn('inline-block size-2 rounded-full', HEALTH_DOT[health])} />
          {statusText}
        </span>
        <span className="text-muted-foreground">{t`Profile`}</span>
        <span className="truncate">{profile}</span>
        <span className="text-muted-foreground">{t`Tabs`}</span>
        <span className="truncate" data-testid="browser-card-tabs">
          {tabText}
        </span>
        {uses.length > 0 && (
          <>
            <span className="text-muted-foreground">{t`Used by`}</span>
            <span className="space-y-0.5">
              {uses.map((use) => (
                <span key={use.name} className={cn('flex items-center gap-1.5', !use.ok && 'text-red-500')}>
                  {!use.ok && <span className="inline-block size-2 rounded-full bg-red-500" />}
                  {use.name} · {use.words}
                </span>
              ))}
            </span>
          </>
        )}
      </div>
      <div className="mt-3 flex gap-1.5">
        {actions.map((a) => (
          <button
            key={a.testid}
            type="button"
            onClick={a.run}
            disabled={a.busy}
            data-testid={a.testid}
            className={cn(
              'h-7 rounded-md px-2.5 text-xs disabled:opacity-60',
              a.primary ? 'bg-primary text-primary-foreground hover:bg-primary/90' : 'border border-border hover:bg-accent',
            )}
          >
            {a.label}
          </button>
        ))}
      </div>
      {children}
    </div>
  );
}
