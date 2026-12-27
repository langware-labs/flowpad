import { Fragment, type ReactNode } from 'react';
import { Check, Globe, RefreshCw } from 'lucide-react';
import { IconButton } from '@src/components/agent-resources/parts';
import { cn } from '@src/lib/utils';
import { type BrowserDot, DOT_CLASS } from './channel-browser';

export interface BrowserLineOption {
  id: string;
  name: string;
  /** What it is one of ("Browser", "Tab"): said once, above the first of them. */
  group?: string;
  /** The current one: checked. */
  on?: boolean;
  /** Not pickable (another owner's tab): greyed, no click. */
  off?: boolean;
  pick: () => void;
}

export interface BrowserLineAction {
  label: string;
  title?: string;
  run: () => void;
}

/** One browser line — the browser's name (a click opens the list), its status as a dot and a word, and the
 *  one link or button its state calls for — as a channel's row and a session's tab card both show it. One design:
 *  `ChannelBrowserLine` and `SessionTabLine` only decide the words. */
export function BrowserLineView({
  testId,
  className,
  title,
  name,
  dot,
  word,
  onName,
  link,
  refresh,
  button,
  busy,
  options,
  action,
}: {
  /** `channel-browser` / `session-tab`: the line's test ids are built from it. */
  testId: string;
  className?: string;
  title: string;
  name: string;
  dot: BrowserDot;
  word: string;
  onName: () => void;
  /** The tab's site, before the word: a click shows that tab. */
  link?: BrowserLineAction;
  /** Read the tab again: an icon, its label on hover. */
  refresh?: BrowserLineAction;
  button?: BrowserLineAction;
  /** The link, refresh or button is at work: no second click. */
  busy?: boolean;
  /** The list under the line, when it is open. */
  options?: BrowserLineOption[] | null;
  /** What the button does, for tests and styles (`show`, `open`, …). */
  action?: string;
}): ReactNode {
  return (
    <div className={cn('text-[11px]', className)} data-testid={testId} data-dot={dot} data-action={action}>
      <div className="flex items-center gap-2" title={title}>
        <Globe className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="min-w-0 flex-1">
          <button
            type="button"
            onClick={onName}
            className="block max-w-full truncate text-left text-foreground hover:underline"
            data-testid={`${testId}-name`}
          >
            {name}
          </button>
          <span
            className={cn('flex items-center gap-1', dot === 'warn' ? 'text-amber-600' : 'text-muted-foreground')}
            data-testid={`${testId}-status`}
          >
            <span className={cn('inline-block size-1.5 shrink-0 rounded-full', DOT_CLASS[dot])} />
            {link && (
              <>
                <button
                  type="button"
                  onClick={link.run}
                  disabled={busy}
                  title={link.title}
                  className="max-w-[75%] shrink-0 truncate underline underline-offset-2 hover:text-foreground disabled:opacity-60"
                  data-testid={`${testId}-link`}
                >
                  {link.label}
                </button>
                <span aria-hidden="true">·</span>
              </>
            )}
            <span className="truncate">{word}</span>
          </span>
        </span>
        {refresh && (
          <IconButton
            icon={RefreshCw}
            label={refresh.label}
            onClick={refresh.run}
            disabled={busy}
            testId={`${testId}-refresh`}
          />
        )}
        {button && (
          <button
            type="button"
            onClick={button.run}
            disabled={busy}
            title={button.title}
            className="shrink-0 rounded-md border border-border px-2 py-0.5 text-[11px] hover:bg-accent disabled:opacity-60"
            data-testid={`${testId}-action`}
          >
            {button.label}
          </button>
        )}
      </div>
      {options && (
        <div
          className="mt-1 max-h-72 overflow-y-auto rounded-md border border-border bg-popover py-1"
          data-testid={`${testId}-list`}
        >
          {options.map((o, i) => (
            <Fragment key={o.id}>
              {o.group && o.group !== options[i - 1]?.group && (
                <div className={cn('px-2 pb-0.5 pt-1 text-muted-foreground', i > 0 && 'mt-1 border-t border-border')}>
                  {o.group}
                </div>
              )}
              <button
                type="button"
                disabled={o.off}
                onClick={o.pick}
                className={cn(
                  'flex w-full items-start gap-1.5 px-2 py-1 text-start text-[12px] leading-snug hover:bg-accent',
                  o.off && 'opacity-60 hover:bg-transparent',
                )}
                data-testid={`${testId}-option`}
                data-option={o.id}
              >
                <Check
                  className={cn('mt-0.5 size-3.5 shrink-0', o.on ? 'opacity-100' : 'opacity-0')}
                  aria-hidden="true"
                />
                <span className="min-w-0 break-words">{o.name}</span>
              </button>
            </Fragment>
          ))}
        </div>
      )}
    </div>
  );
}
