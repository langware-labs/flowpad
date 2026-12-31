import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { isWorking, type UserWarning } from '@sdk';
import { ArrowUpCircle, Info } from 'lucide-react';
import { ProcessRunLine } from '@src/components/agentic-progress/shared/process-run-line';
import { useProcessesForTarget } from '@src/components/entity-execution-panel/hooks/useProcessesForTarget';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation';
import { mostRecentProcess } from '@src/utils/process-recency';
import type { AppError, Fix } from './app-error';
import { ErrorCard } from './ErrorCard';
import { ErrorIcon } from './ErrorChip';
import { useErrors } from './ErrorsProvider';
import { installPrompt, installTarget, useWarningAction } from './use-warning-action';

const LINE =
  'flex h-9 cursor-pointer items-center gap-2 border-b border-border/40 px-3 text-sm last:border-b-0 hover:bg-muted/40';
const LINE_BUTTON =
  'inline-flex h-6 shrink-0 items-center rounded-md bg-muted px-2 text-xs font-medium text-foreground hover:bg-muted/80 disabled:opacity-60';

/** A line's words: what it is about, then what is the matter. */
function Words({ name, line }: { name: string; line: string }) {
  return (
    <span className="min-w-0 flex-1 truncate" title={line || undefined}>
      <span dir="auto" className="font-medium text-foreground">
        {name}
      </span>
      {line && (
        <>
          <span className="mx-1 text-muted-foreground">—</span>
          <span dir="auto" className="text-muted-foreground">
            {line}
          </span>
        </>
      )}
    </span>
  );
}

/** Errors as lines, each with its fix at the end; pressing one opens its card under it. */
export function ErrorLines({ errors, onLeave }: { errors: AppError[]; onLeave: () => void }) {
  const { busy, run } = useErrors();
  const [open, setOpen] = useState<string | null>(null);
  const fixIt = (error: AppError, fix: Fix) => {
    setOpen(error.key); // what comes of it is said on the card
    void run(error, fix);
  };
  return (
    <>
      {errors.map((error) => {
        const { key, fixes } = error;
        const shown = open === key;
        return (
          <div
            key={key}
            className="border-b border-border/40 last:border-b-0"
            data-testid="error-line"
            data-error={key}
          >
            <div
              role="button"
              tabIndex={0}
              aria-expanded={shown}
              className={cn(LINE, 'border-b-0', shown && 'bg-muted/40')}
              onClick={() => setOpen(shown ? null : key)}
              onKeyDown={(e) => {
                if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return;
                e.preventDefault();
                setOpen(shown ? null : key);
              }}
            >
              <ErrorIcon error={error} className="size-4" />
              <Words name={error.name} line={error.line} />
              {!shown && fixes[0] && (
                <button
                  type="button"
                  className={LINE_BUTTON}
                  disabled={busy.has(key)}
                  onClick={(e) => {
                    e.stopPropagation();
                    fixIt(error, fixes[0]);
                  }}
                  data-testid="error-line-fix"
                >
                  {fixes[0].label}
                </button>
              )}
            </div>
            {shown && (
              <div className="mx-3 mb-3 mt-1 rounded-md border bg-popover p-3 text-popover-foreground">
                <ErrorCard error={error} onLeave={onLeave} />
              </div>
            )}
          </div>
        );
      })}
    </>
  );
}

/** Every open error, one line each, and below them what is not one: an update, something to tidy. */
export function ErrorsList({
  errors,
  updates,
  onLeave,
}: {
  errors: AppError[];
  updates: UserWarning[];
  onLeave: () => void;
}) {
  const { t } = useLingui();
  const { dismiss } = useErrors();
  const count = errors.length;
  return (
    <div className="flex min-h-0 flex-col" data-testid="errors-list">
      <div className="flex shrink-0 items-center gap-2 border-b px-3 py-2">
        <span className="text-sm font-semibold">
          <Trans>Errors</Trans>
        </span>
        {count > 0 && (
          <span
            className="flex h-4 min-w-4 items-center justify-center rounded-full bg-red-600 px-1 text-[9px] font-bold leading-none text-white"
            data-testid="errors-count"
          >
            {count}
          </span>
        )}
        {count > 0 && (
          <button
            type="button"
            className="ms-auto rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
            onClick={() => errors.forEach((error) => void dismiss(error))}
            data-testid="errors-dismiss-all"
          >
            <Trans>Dismiss all</Trans>
          </button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <ErrorLines errors={errors} onLeave={onLeave} />
        {!count && <p className="px-3 py-3 text-xs text-muted-foreground">{t`Nothing is broken`}</p>}
        {updates.length > 0 && (
          <div className="border-t" data-testid="errors-updates">
            <p className="px-3 pb-0.5 pt-2 text-[11px] font-medium text-muted-foreground">
              <Trans>Updates</Trans>
            </p>
            {updates.map((update) => (
              <UpdateLine key={update.id} update={update} onLeave={onLeave} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/** Something that is not broken: installed in the background, its run shown under the line, or looked at on its page. */
function UpdateLine({ update, onLeave }: { update: UserWarning; onLeave: () => void }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const act = useWarningAction();
  const installs = !!installPrompt(update);
  const { processes } = useProcessesForTarget(installs ? installTarget(update) : undefined);
  const run = useMemo(() => mostRecentProcess(processes), [processes]);
  // One run at a time: the button is off while it is being started and while it is working.
  const [starting, setStarting] = useState(false);
  const busy = starting || (!!run && isWorking(run.status));
  const Icon = installs ? ArrowUpCircle : Info;
  const go = async () => {
    if (!installs) onLeave();
    setStarting(true);
    await act(update).finally(() => setStarting(false));
  };
  return (
    <div
      className="border-b border-border/40 last:border-b-0"
      data-testid="error-update"
      title={[update.line && update.message, update.description].filter(Boolean).join('\n')}
    >
      <div className={cn(LINE, 'cursor-default border-b-0')}>
        <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <Words
          name={update.line?.name ?? update.message}
          line={update.line?.text ?? (installs ? '' : (update.description ?? ''))}
        />
        <button
          type="button"
          className={LINE_BUTTON}
          disabled={busy}
          onClick={() => void go()}
          data-testid="error-update-act"
        >
          {installs ? t`Install` : t`Review`}
        </button>
      </div>
      {run && (
        <div className="mx-3 mb-2 ms-9">
          <ProcessRunLine process={run} onOpenInTerminal={() => navigation.openDock(run.terminalDockPointer)} />
        </div>
      )}
    </div>
  );
}
