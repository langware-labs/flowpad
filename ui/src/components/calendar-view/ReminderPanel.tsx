/** The person's reminder beside the list: when, the form that changes or removes it while it waits, and the way to what
 *  it is about. */
import { Trans, useLingui } from '@lingui/react/macro';
import { AlarmClock } from 'lucide-react';
import { RemindForm } from '@src/components/needs-you/NeedsYouRemind';
import { useNeedsYou } from '@src/components/needs-you/use-needs-you';
import { reminderDock } from '@src/components/needs-you/waiting-items';
import { Button } from '@src/components/ui/button';
import { Card } from '@src/components/ui/card';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { dayAndTime, type AutomationRun } from './calendar-entries';
import { PanelClose } from './PanelClose';

export function ReminderPanel({ row, onClose }: { row: AutomationRun; onClose: () => void }) {
  const { t, i18n } = useLingui();
  const navigation = useNavigationActions();
  const { run } = row;
  const reminder = useNeedsYou().reminders.find(({ id }) => id === run.trigger_id);
  const dock = reminderDock(run.reminds ?? '');
  const at = dayAndTime(row.start, new Date(), i18n.locale || undefined);
  return (
    <Card className="p-5 text-sm" data-testid="calendar-reminder" data-entry={row.id}>
      <div className="flex items-start justify-between gap-2">
        <h2 dir="auto" className="min-w-0 flex-1 break-words text-lg font-semibold">
          {run.name}
        </h2>
        <PanelClose onClose={onClose} />
      </div>
      <p className="mb-3 mt-4 flex gap-3">
        <AlarmClock className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
        {run.status === 'upcoming' ? t`Reminder · ${at}` : t`Reminded · ${at}`}
      </p>
      {reminder && <RemindForm reminder={reminder} onSave={reminder.change} onDone={onClose} />}
      {dock && (
        <Button className="mt-4" onClick={() => navigation.openDock(dock)} data-testid="calendar-reminder-open">
          <Trans>Open</Trans>
        </Button>
      )}
    </Card>
  );
}
