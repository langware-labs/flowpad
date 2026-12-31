/** One run of an automation beside the list: what the automation does, when it runs next and how it last went. */
import type { ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { CalendarDays, Clock, History, SquareTerminal, X, Zap, type LucideIcon } from 'lucide-react';
import { Trigger, TypeId } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Card } from '@src/components/ui/card';
import { AutomationSwitch } from '@src/components/automations/AutomationRow';
import { useAutomationControls } from '@src/components/automations/use-automation-controls';
import { nextRunOf, useAutomationWords } from '@src/components/automations/automation-words';
import { RelatedItems } from '@src/components/related-items/RelatedItems';
import type { RelatedGroup } from '@src/components/related-items/related-filter';
import { useAutomation } from '@src/hooks/automations/useAutomations';
import { useProjectName } from '@src/hooks/use-project-name';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { dayAndTime, formatter, type AutomationRun } from './calendar-entries';
import { useEnded, useHowOften } from './run-words';

/** Its project is said above, and every message about it carries it: there when asked for, as on a task. */
const STARTS_HIDDEN: readonly RelatedGroup[] = ['messages', 'project'];

function Row({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
      <dd>{children}</dd>
    </div>
  );
}

interface Props {
  /** Null: the address names a run that is not listed (its automation was removed, or it left the window). */
  row: AutomationRun | null;
  /** Without it the card has no close button: what it is in has its own. */
  onClose?: () => void;
  /** Opened from a message (`MessageAutomationPanel`): how that one ended and when the automation runs, in words, and
   *  whether the automation was deleted since. */
  message?: { ended: string; outcome: string; when: string; gone: boolean };
}

export function AutomationRunPanel({ row, onClose, message }: Props) {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  const words = useAutomationWords();
  const howOften = useHowOften();
  const ended = useEnded();
  const { navigation } = useDockNavigation();
  const { automation } = useAutomation(row?.run.trigger_id);
  const controls = useAutomationControls();
  const project = useProjectName(automation?.group === 'project' ? automation.project_id : null);
  const close = onClose && (
    <button
      type="button"
      onClick={onClose}
      title={t`Close`}
      aria-label={t`Close`}
      className="grid size-6 shrink-0 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
      data-testid="calendar-entry-close"
    >
      <X className="size-4" />
    </button>
  );
  if (!row)
    return (
      <Card className="flex items-start justify-between gap-2 p-5 text-sm" data-testid="calendar-entry-gone">
        <Trans>This run is no longer on your calendar.</Trans>
        {close}
      </Card>
    );

  const { run } = row;
  const now = new Date();
  const near = (iso: string | null | undefined) => (iso ? dayAndTime(new Date(iso), now, locale) : '');
  const next = automation ? near(nextRunOf(automation)) : '';
  const last = automation?.last_run;
  const lastAt = near(last?.ts);
  // "Every day at 8:00 AM"; one that runs all day long says only how often.
  const often = howOften(run);
  const time = formatter(locale, { timeStyle: 'short' }).format(row.start);
  const at = dayAndTime(row.start, now, locale);
  const rhythm = run.all_day ? often : often ? t`${often} at ${time}` : at;
  // A run that went well reads as it does on its row.
  const lastStatus = !last ? '' : last.status === 'succeeded' ? t`Done` : words.status(last.status);
  const session = run.session_name || '';
  // A row that already ran says how THAT run went — and, when it failed, why.
  const off = run.status === 'off';
  const ran = run.status !== 'upcoming' && !off;
  const times = run.runs;
  const ranLine = message ? message.ended : run.all_day ? t`Ran ${times} times` : t`Ran · ${at}`;
  const trigger = run.trigger_id;
  const when = message ? message.when : run.when && rhythm;
  return (
    <Card className="p-5 text-sm" data-testid="calendar-run" data-entry={row.id}>
      <div className="flex items-start justify-between gap-2">
        <h2 dir="auto" className="min-w-0 flex-1 break-words text-lg font-semibold">
          {run.name || <Trans>Untitled automation</Trans>}
        </h2>
        {automation && (
          <span className="mt-1 flex shrink-0 items-center">
            <AutomationSwitch
              automation={automation}
              busy={controls.switching}
              onToggle={(on) => controls.setOn(automation, on)}
              testId="calendar-run-toggle"
            />
          </span>
        )}
        {close}
      </div>
      {ran && (
        <div
          className={cn(
            'mt-4 rounded-md border p-3',
            run.status === 'failed' ? 'border-destructive bg-destructive/10' : 'border-border bg-muted/30',
          )}
          data-testid="calendar-run-outcome"
          data-status={run.status}
        >
          <div className="font-medium">
            {ranLine}
            <span className="text-muted-foreground"> · {message ? message.outcome : ended(run)}</span>
          </div>
          {run.error && (
            <p dir="auto" className="mt-1 whitespace-pre-wrap break-words text-xs" data-testid="calendar-run-error">
              {run.error}
            </p>
          )}
        </div>
      )}
      {off && (
        <div className="mt-4 rounded-md border border-border bg-muted/30 p-3" data-testid="calendar-run-off">
          <div className="font-medium">
            <Trans>Off</Trans>
            <span className="text-muted-foreground"> · <Trans>does not run until you turn it on</Trans></span>
          </div>
        </div>
      )}
      <dl className="mt-4 space-y-3">
        {when && (
          <Row icon={CalendarDays}>
            <span data-testid="calendar-run-when">{when}</span>
          </Row>
        )}
        {next && <Row icon={Clock}>{t`Next run · ${next}`}</Row>}
        {last && last.id !== run.run_id && (
          <Row icon={History}>
            {t`Last run · ${lastAt}`}
            <span className="text-muted-foreground"> · {lastStatus}</span>
          </Row>
        )}
        {run.session_type_id && (
          <Row icon={SquareTerminal}>
            <button
              type="button"
              className="text-start hover:underline"
              onClick={() => navigation.openDock(DockPointer.forShell(run.session_type_id ?? undefined))}
              data-testid="calendar-run-session"
            >
              {session ? t`Session · ${session}` : t`Session`}
            </button>
          </Row>
        )}
        <Row icon={Zap}>{project ? t`Automations · ${project}` : t`Automations`}</Row>
      </dl>
      {message?.gone ? (
        <p className="mt-4 text-muted-foreground" data-testid="calendar-run-gone">
          <Trans>This automation was deleted.</Trans>
        </p>
      ) : (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <Button
            onClick={() => navigation.openDock(DockPointer.forAutomations({ trigger }))}
            data-testid="calendar-run-open"
          >
            {message ? <Trans>Edit automation</Trans> : <Trans>Open automation</Trans>}
          </Button>
          <Button
            variant="outline"
            onClick={() => navigation.openDock(DockPointer.forAutomations({ trigger, tab: 'runs', run: run.run_id }))}
            data-testid="calendar-run-runs"
          >
            <History />
            {run.run_id ? <Trans>View run</Trans> : <Trans>Runs</Trans>}
          </Button>
        </div>
      )}
      {automation && (
        <div className="-mx-2 mt-4 border-t border-border pt-2">
          <RelatedItems
            typeId={new TypeId(Trigger.type, trigger)}
            place="automation"
            startsHidden={STARTS_HIDDEN}
            compact={{}}
          />
        </div>
      )}
    </Card>
  );
}
