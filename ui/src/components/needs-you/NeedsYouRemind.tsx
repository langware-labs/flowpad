import { useEffect, useMemo, useState } from 'react';
import { AlarmClock, ArrowLeft } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import type { AgenticProcess } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { cn } from '@src/lib/utils';

/** The lists' small button size. */
export const COMPACT = 'h-6 px-2';

/**
 * "Remind me" on a session, in its tab's card: the clock beside Dismiss, and the form it opens. The session leaves
 * the "needs you" list now and comes back at the chosen time, with an optional prompt sent into it first. A waiting
 * reminder shows on its clock (the time). The list's own "Later" (`LaterChoices`) offers the same times, one press each.
 */

const HOUR = 3_600_000;

/** `d` at 09:00, local. */
const nineOn = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate(), 9, 0, 0, 0);

/** The time choices, from `now`: in 1 hour, in 3 hours, tomorrow 09:00, the next Monday 09:00. */
export function reminderChoices(now: Date): { key: string; at: Date }[] {
  const tomorrow = nineOn(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1));
  const toMonday = (8 - now.getDay()) % 7 || 7;
  const monday = nineOn(new Date(now.getFullYear(), now.getMonth(), now.getDate() + toMonday));
  return [
    { key: '1h', at: new Date(now.getTime() + HOUR) },
    { key: '3h', at: new Date(now.getTime() + 3 * HOUR) },
    { key: 'tomorrow', at: tomorrow },
    { key: 'monday', at: monday },
  ];
}

/** `datetime-local`'s value for `d` (local time, minutes). */
export const localInput = (d: Date) => {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
};

function useClock() {
  const { i18n } = useLingui();
  return useMemo(() => {
    const locale = i18n.locale || undefined;
    return {
      time: new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' }),
      dayTime: new Intl.DateTimeFormat(locale, { weekday: 'short', hour: '2-digit', minute: '2-digit' }),
      day: new Intl.DateTimeFormat(locale, { weekday: 'short' }),
    };
  }, [i18n.locale]);
}

/** What a time choice is called: "In 1 hour", "Tomorrow 09:00", "Mon 09:00". */
function useChoiceLabel() {
  const { t } = useLingui();
  const fmt = useClock();
  return ({ key, at }: { key: string; at: Date }) =>
    key === '1h'
      ? t`In 1 hour`
      : key === '3h'
        ? t`In 3 hours`
        : key === 'tomorrow'
          ? t`Tomorrow ${fmt.time.format(at)}`
          : `${fmt.day.format(at)} ${fmt.time.format(at)}`;
}

/** The time choices as buttons, one press each; `chosen` is the one drawn as picked. */
export function TimeChoices({
  choices,
  chosen,
  busy,
  onPick,
  testId,
}: {
  choices: { key: string; at: Date }[];
  chosen?: string;
  busy?: boolean;
  onPick: (at: Date) => void;
  testId: string;
}) {
  const label = useChoiceLabel();
  return choices.map((choice) => (
    <Button
      key={choice.key}
      type="button"
      variant="outline"
      size="sm"
      className={cn(COMPACT, chosen === choice.key && 'border-primary bg-primary/10 text-primary')}
      disabled={busy}
      onClick={() => onPick(choice.at)}
      data-testid={`${testId}-${choice.key}`}
    >
      {label(choice)}
    </Button>
  ));
}

/** The clock beside Dismiss: plain, or the waiting reminder's time. */
export function RemindButton({ process, onClick }: { process: AgenticProcess; onClick: () => void }) {
  const { t } = useLingui();
  const fmt = useClock();
  if (process.reminder_at) {
    const when = fmt.dayTime.format(new Date(process.reminder_at));
    return (
      <button
        type="button"
        className="-me-1 flex h-6 shrink-0 items-center gap-1 rounded-md bg-primary/10 px-1.5 text-xs font-medium text-primary hover:bg-accent"
        title={t`Reminder at ${when}: edit or remove`}
        onClick={onClick}
        data-testid="needs-you-remind-set"
      >
        <AlarmClock className="h-3.5 w-3.5" />
        {when}
      </button>
    );
  }
  return (
    <button
      type="button"
      className="-me-1 shrink-0 rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
      title={t`Remind me: off the list now, back at the time you pick`}
      aria-label={t`Remind me`}
      onClick={onClick}
      data-testid="needs-you-remind"
    >
      <AlarmClock className="h-3.5 w-3.5" />
    </button>
  );
}

/** The form under it: time choices, an optional prompt. New → Remind me; a waiting one → Remove reminder / Save. */
export function RemindForm({
  process,
  onBack,
  onDone,
}: {
  process: AgenticProcess;
  onBack: () => void;
  onDone: () => void;
}) {
  const { t } = useLingui();
  const editing = Boolean(process.reminder_at);
  const choices = useMemo(() => reminderChoices(new Date()), []);
  const [at, setAt] = useState<Date | null>(editing ? new Date(process.reminder_at as string) : choices[2].at);
  const [picking, setPicking] = useState(false);
  const [prompt, setPrompt] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!editing) return;
    let live = true;
    void process.reminder().then((r) => {
      if (!live || !r) return;
      setPrompt(r.prompt);
      setAt(new Date(r.at));
    });
    return () => {
      live = false;
    };
  }, [editing, process]);

  const chosen = choices.find((c) => at && c.at.getTime() === at.getTime())?.key;

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError('');
    try {
      await work();
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  const save = () => at && run(() => process.remind(at.toISOString(), prompt.trim() || undefined));

  return (
    <div className="mt-1.5 flex flex-col gap-1.5" data-testid="remind-form">
      <div className="flex flex-wrap items-center gap-2">
        <TimeChoices
          choices={choices}
          chosen={picking ? undefined : chosen}
          onPick={(time) => {
            setPicking(false);
            setAt(time);
          }}
          testId="remind-choice"
        />
        {picking || (at && !chosen) ? (
          <Input
            type="datetime-local"
            className="h-6 w-auto px-2 text-xs md:text-xs"
            value={at ? localInput(at) : ''}
            onChange={(e) => setAt(e.target.value ? new Date(e.target.value) : null)}
            data-testid="remind-pick-input"
          />
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className={COMPACT}
            onClick={() => setPicking(true)}
            data-testid="remind-pick"
          >
            {t`Pick a time…`}
          </Button>
        )}
      </div>
      <form
        className="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Input
          className="h-6 min-w-0 flex-1 px-2 text-xs md:text-xs"
          placeholder={t`Prompt to send then (optional)`}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          data-testid="remind-prompt"
        />
        {editing && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className={COMPACT}
            disabled={busy}
            title={t`Cancel this reminder`}
            onClick={() => void run(() => process.cancelReminder())}
            data-testid="remind-remove"
          >
            {t`Remove reminder`}
          </Button>
        )}
        <Button
          type="submit"
          size="sm"
          className={COMPACT}
          disabled={busy || !at}
          title={editing ? t`Keep the reminder with these changes` : t`Dismiss it now; it comes back at this time`}
          data-testid={editing ? 'remind-save' : 'remind-set'}
        >
          {editing ? t`Save` : t`Remind me`}
        </Button>
        <button
          type="button"
          className="shrink-0 rounded-md p-0.5 text-muted-foreground hover:text-foreground"
          title={t`Back`}
          aria-label={t`Back`}
          onClick={onBack}
          data-testid="remind-back"
        >
          <ArrowLeft className="h-3 w-3 rtl:-scale-x-100" />
        </button>
      </form>
      {error && (
        <div
          className="rounded-md border border-destructive bg-destructive/10 px-2 py-1 text-foreground"
          data-testid="remind-error"
        >
          {error}
        </div>
      )}
    </div>
  );
}
